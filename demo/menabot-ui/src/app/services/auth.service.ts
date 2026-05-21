import { Injectable, inject, signal, computed } from '@angular/core';
import { Router } from '@angular/router';
import { DEFAULT_RANK, RankInfo, RANKS } from '../models/rank.models';

const AUTH_KEY = 'menabot_user_email';
const RANK_CODE_KEY = 'menabot_user_rank_code';
const RANK_NAME_KEY = 'menabot_user_rank_name';
const GUI_KEY = 'menabot_user_gui';
const LOCATION_KEY = 'menabot_user_location';
const SERVICE_LINE_KEY = 'menabot_user_service_line';
const DEFAULT_GUI = '1016409';  // demo user GUI present in tests/output.xlsx
const DEFAULT_LOCATION = 'United Arab Emirates';  // demo default country
const DEFAULT_SERVICE_LINE = '';  // empty → login form forces explicit choice

@Injectable({ providedIn: 'root' })
export class AuthService {
  private readonly router = inject(Router);

  readonly userEmail = signal('');
  readonly isLoggedIn = signal(false);

  /**
   * Mandatory rank fields — sent on every chat request.
   * Defaults to DEFAULT_RANK for demo logins; can be overridden via setRank().
   */
  readonly userRankCode = signal<number>(DEFAULT_RANK.rank_code);
  readonly userRankName = signal<string>(DEFAULT_RANK.rank_name);

  /**
   * Mandatory GUI (Employee ID) — sent on every chat request.
   * Used by the Expense and Scorecard agents for row-level security.
   */
  readonly userGui = signal<string>(DEFAULT_GUI);

  /**
   * Mandatory location (user's country, full name) — sent on every chat request.
   * Used by the RAG generate node to add a "What applies to YOU" section
   * when policies vary by country.
   */
  readonly userLocation = signal<string>(DEFAULT_LOCATION);

  /**
   * Mandatory service line — sent on every chat request.
   * Drives service-line-aware personalisation (e.g. PQ membership reimbursement).
   */
  readonly userServiceLine = signal<string>(DEFAULT_SERVICE_LINE);

  /** Full rank entry resolved from current code+name. */
  readonly userRank = computed<RankInfo>(() => {
    const code = this.userRankCode();
    const name = this.userRankName();
    return (
      RANKS.find(r => r.rank_code === code && r.rank_name === name) ??
      RANKS.find(r => r.rank_code === code) ??
      DEFAULT_RANK
    );
  });

  readonly displayName = computed(() => {
    const email = this.userEmail();
    if (!email) return '';
    const name = email.split('@')[0];
    return name
      .split('.')
      .map(part => part.charAt(0).toUpperCase() + part.slice(1))
      .join(' ');
  });

  readonly userInitial = computed(() => {
    const name = this.displayName();
    return name ? name.charAt(0).toUpperCase() : '?';
  });

  constructor() {
    this.checkAuth();
  }

  login(email: string, rank?: RankInfo, gui?: string, location?: string, serviceLine?: string): boolean {
    if (!email.endsWith('@gds.ey.com')) return false;
    localStorage.setItem(AUTH_KEY, email);
    this.userEmail.set(email);
    this.isLoggedIn.set(true);
    // Persist rank too (defaults to DEFAULT_RANK when caller passes nothing).
    const r = rank ?? DEFAULT_RANK;
    this.setRank(r);
    // Persist GUI (defaults to DEFAULT_GUI when caller passes nothing).
    this.setGui((gui ?? DEFAULT_GUI).trim() || DEFAULT_GUI);
    // Persist location (defaults to DEFAULT_LOCATION when caller passes nothing).
    this.setLocation((location ?? DEFAULT_LOCATION).trim() || DEFAULT_LOCATION);
    // Persist service line (caller MUST provide; falls back to empty → callers should validate).
    this.setServiceLine((serviceLine ?? DEFAULT_SERVICE_LINE).trim());
    return true;
  }

  /** Update the active rank and persist it to localStorage. */
  setRank(rank: RankInfo): void {
    this.userRankCode.set(rank.rank_code);
    this.userRankName.set(rank.rank_name);
    localStorage.setItem(RANK_CODE_KEY, String(rank.rank_code));
    localStorage.setItem(RANK_NAME_KEY, rank.rank_name);
  }

  /** Update the active GUI and persist it to localStorage. */
  setGui(gui: string): void {
    this.userGui.set(gui);
    localStorage.setItem(GUI_KEY, gui);
  }

  /** Update the active location (country) and persist it to localStorage. */
  setLocation(location: string): void {
    this.userLocation.set(location);
    localStorage.setItem(LOCATION_KEY, location);
  }

  /** Update the active service line and persist it to localStorage. */
  setServiceLine(serviceLine: string): void {
    this.userServiceLine.set(serviceLine);
    localStorage.setItem(SERVICE_LINE_KEY, serviceLine);
  }

  logout(): void {
    localStorage.removeItem(AUTH_KEY);
    localStorage.removeItem(RANK_CODE_KEY);
    localStorage.removeItem(RANK_NAME_KEY);
    localStorage.removeItem(GUI_KEY);
    localStorage.removeItem(LOCATION_KEY);
    localStorage.removeItem(SERVICE_LINE_KEY);
    this.userEmail.set('');
    this.isLoggedIn.set(false);
    this.userRankCode.set(DEFAULT_RANK.rank_code);
    this.userRankName.set(DEFAULT_RANK.rank_name);
    this.userGui.set(DEFAULT_GUI);
    this.userLocation.set(DEFAULT_LOCATION);
    this.userServiceLine.set(DEFAULT_SERVICE_LINE);
    this.router.navigate(['/login']);
  }

  private checkAuth(): void {
    const email = localStorage.getItem(AUTH_KEY);
    if (email) {
      this.userEmail.set(email);
      this.isLoggedIn.set(true);
    }
    const storedCode = localStorage.getItem(RANK_CODE_KEY);
    const storedName = localStorage.getItem(RANK_NAME_KEY);
    if (storedCode && storedName) {
      const code = Number(storedCode);
      if (!Number.isNaN(code)) {
        this.userRankCode.set(code);
        this.userRankName.set(storedName);
      }
    }
    const storedGui = localStorage.getItem(GUI_KEY);
    if (storedGui) {
      this.userGui.set(storedGui);
    }
    const storedLocation = localStorage.getItem(LOCATION_KEY);
    if (storedLocation) {
      this.userLocation.set(storedLocation);
    }
    const storedServiceLine = localStorage.getItem(SERVICE_LINE_KEY);
    if (storedServiceLine) {
      this.userServiceLine.set(storedServiceLine);
    }
  }
}
