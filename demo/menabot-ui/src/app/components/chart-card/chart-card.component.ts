import {
  ChangeDetectionStrategy,
  Component,
  Input,
  computed,
  signal,
} from '@angular/core';
import { CommonModule } from '@angular/common';
import { BaseChartDirective } from 'ng2-charts';
import type { Chart, ChartConfiguration, ChartType, Plugin } from 'chart.js';
import { ChartSpec } from '../../models/chat.models';

/**
 * Renders a Chart.js chart from a backend-supplied spec.
 *
 * The spec is Chart.js-compatible, so the component is a thin pass-through
 * to <canvas baseChart>; styling/theming defaults are applied here so all
 * agent charts share the EY look.
 */

/**
 * Crosshair + active-tick highlight plugin — Claude/Copilot/Recharts-style.
 * Makes the active category unambiguous:
 *   1. Solid bright guide line through the active point (vertical for
 *      'indexAxis: x', horizontal for 'indexAxis: y').
 *   2. Filled marker dot at the active data point.
 *   3. Yellow tinted box behind the active x-tick label so the user
 *      can SEE which category the tooltip refers to.
 * Skips radial charts.
 */
const crosshairPlugin: Plugin = {
  id: 'menabotCrosshair',
  afterDatasetsDraw(chart: Chart) {
    const t: any = (chart as any).tooltip;
    if (!t || !t.opacity) return;
    const pts = t.getActiveElements?.() ?? t._active ?? [];
    if (!pts.length) return;

    const indexAxis =
      ((chart.options as any)?.indexAxis as 'x' | 'y' | undefined) ?? 'x';
    const horizontal = indexAxis === 'y';

    const el: any = pts[0].element;
    const px = el?.x;
    const py = el?.y;
    if (px == null || py == null) return;

    const area = chart.chartArea;
    if (!area) return;

    const ctx = chart.ctx;
    ctx.save();

    // 1) Bright solid guide line — primary visual cue.
    ctx.beginPath();
    ctx.lineWidth = 1.5;
    ctx.strokeStyle = 'rgba(255, 230, 0, 0.85)';
    if (horizontal) {
      ctx.moveTo(area.left, py);
      ctx.lineTo(area.right, py);
    } else {
      ctx.moveTo(px, area.top);
      ctx.lineTo(px, area.bottom);
    }
    ctx.stroke();

    // 2) Filled marker dot at the active data point.
    ctx.beginPath();
    ctx.fillStyle = '#ffe600';
    ctx.arc(px, py, 4.5, 0, Math.PI * 2);
    ctx.fill();

    // 3) Highlight the active category-axis tick label.
    const categoryScale = horizontal ? chart.scales['y'] : chart.scales['x'];
    const index = pts[0].index;
    if (categoryScale && index != null) {
      const tickPos = categoryScale.getPixelForTick?.(index);
      if (tickPos != null) {
        ctx.fillStyle = 'rgba(255, 230, 0, 0.18)';
        if (horizontal) {
          // Tick sits along the left edge — paint a slim band at that y.
          const halfHeight = 9;
          ctx.fillRect(
            area.left - categoryScale.width,
            tickPos - halfHeight,
            categoryScale.width,
            halfHeight * 2,
          );
        } else {
          // Tick sits below the chart area — paint a slim band at that x.
          const halfWidth = 28;
          ctx.fillRect(
            tickPos - halfWidth,
            area.bottom,
            halfWidth * 2,
            categoryScale.height,
          );
        }
      }
    }

    ctx.restore();
  },
};

@Component({
  selector: 'app-chart-card',
  standalone: true,
  imports: [CommonModule, BaseChartDirective],
  templateUrl: './chart-card.component.html',
  styleUrl: './chart-card.component.scss',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class ChartCardComponent {
  readonly specSignal = signal<ChartSpec | null>(null);

  /** Per-chart plugin list — only inject the crosshair on cartesian charts. */
  readonly plugins = computed<Plugin[]>(() =>
    this.isRadial() ? [] : [crosshairPlugin],
  );

  @Input({ required: true }) set spec(value: ChartSpec | null | undefined) {
    this.specSignal.set(value ?? null);
  }

  readonly chartType = computed<ChartType>(
    () => (this.specSignal()?.type ?? 'bar') as ChartType,
  );

  readonly isRadial = computed<boolean>(() => {
    const t = this.chartType();
    return t === 'pie' || t === 'doughnut' || t === 'polarArea' || t === 'radar';
  });

  readonly title = computed<string>(() => this.specSignal()?.title ?? '');

  readonly chartData = computed<ChartConfiguration['data']>(() => {
    const spec = this.specSignal();
    if (!spec) return { labels: [], datasets: [] };
    const data = spec.data as ChartConfiguration['data'];

    // Line charts: enlarge point hit area so tooltips fire reliably, and
    // append two empty trailing ticks on the right so the last real
    // category (e.g. Maternity) owns a proper hover bin instead of being
    // pinned to the chart's right edge with a paper-thin hit zone.
    if (spec.type === 'line') {
      const TRAILING_PAD = 1;
      const labels = Array.isArray(data.labels) ? [...data.labels] : [];
      for (let i = 0; i < TRAILING_PAD; i++) labels.push('');
      data.labels = labels;

      data.datasets = data.datasets.map((ds) => {
        const padded = Array.isArray(ds.data) ? [...ds.data] : [];
        for (let i = 0; i < TRAILING_PAD; i++) padded.push(null as any);
        return {
          pointRadius: 4,
          pointHoverRadius: 6,
          pointHitRadius: 12,
          borderWidth: 2,
          ...ds,
          data: padded,
        };
      });
    }
    return data;
  });

  readonly chartOptions = computed<ChartConfiguration['options']>(() => {
    const spec = this.specSignal();
    const radial = this.isRadial();

    // Detect horizontal bar (indexAxis: 'y') so the interaction axis follows
    // the *category* axis. Falls through to 'x' for line and vertical bars.
    const incoming = (spec?.options ?? {}) as ChartConfiguration['options'];
    const indexAxis =
      ((incoming as any)?.indexAxis as 'x' | 'y' | undefined) ?? 'x';
    const horizontal = indexAxis === 'y';
    const cartesianAxis: 'x' | 'y' = horizontal ? 'y' : 'x';

    // Hover semantics — Claude/Copilot/Recharts style:
    //  - Cartesian (line + bar): 'index' on the category axis,
    //    intersect:false → cursor anywhere over the plot snaps to the
    //    nearest tick; all series at that tick are reported in the
    //    tooltip; crosshair plugin draws a guide line at the active
    //    point so the active tick is unambiguous.
    //  - Radial: 'nearest'.
    const interactionMode: 'nearest' | 'index' = radial ? 'nearest' : 'index';
    const interactionAxis: 'x' | 'y' | 'xy' = radial ? 'xy' : cartesianAxis;

    const base: ChartConfiguration['options'] = {
      responsive: true,
      // Radial charts MUST stay 1:1 or the visible arc and the hit-test
      // geometry diverge (tooltip fires "outside" the visible pie).
      maintainAspectRatio: radial ? true : false,
      interaction: {
        mode: interactionMode,
        intersect: false,
        axis: interactionAxis,
      },
      plugins: {
        legend: {
          position: 'bottom',
          labels: { color: '#c8c8d0', font: { size: 11 } },
        },
        tooltip: {
          enabled: true,
          mode: interactionMode,
          intersect: false,
          position: 'nearest',
          backgroundColor: '#1a1a24',
          titleColor: '#f5f5f7',
          bodyColor: '#c8c8d0',
          borderColor: 'rgba(255, 230, 0, 0.35)',
          borderWidth: 1,
          padding: 10,
        },
      },
      // Cartesian-only styling — never apply to pie/doughnut/radar.
      ...(radial ? {} : {
        scales: {
          x: { ticks: { color: '#8a8a96' }, grid: { color: 'rgba(255,255,255,0.05)' } },
          y: { ticks: { color: '#8a8a96' }, grid: { color: 'rgba(255,255,255,0.05)' } },
        },
      }),
    };

    if (!spec?.options) return base;
    // Drop any scales from incoming options for radial charts.
    const safeIncoming = radial ? { ...incoming, scales: undefined } : incoming;
    return {
      ...base,
      ...safeIncoming,
      // Merge plugin configs so spec-provided plugin options (if any) layer
      // on top of our defaults without wiping the tooltip styling.
      plugins: { ...(base?.plugins ?? {}), ...(safeIncoming?.plugins ?? {}) },
      // Interaction is configured by us — spec-supplied interaction would
      // defeat the crosshair / axis fix, so we keep ours.
      interaction: base.interaction,
    };
  });
}
