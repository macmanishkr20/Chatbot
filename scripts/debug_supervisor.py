"""Run a single query through the full supervisor graph (RAG + LMS + Expense + Scorecard).

Unlike scripts/debug_trace.py which only exercises the RAG sub-graph, this
walks the orchestrator so we can see which sub-agent the supervisor picks.
"""
import asyncio
import json
import logging
import os

os.environ["PYTHONIOENCODING"] = "utf-8"

logging.basicConfig(level=logging.INFO, format="%(name)s | %(message)s")
for noisy in ("httpx", "httpcore", "azure", "openai", "urllib3"):
    logging.getLogger(noisy).setLevel(logging.WARNING)

from langchain_core.messages import HumanMessage
from orchestrator.supervisor import get_graph

QUERY = os.environ.get("DEBUG_QUERY", "scorecard of top 3 employees")


async def main():
    graph = await get_graph()

    state = {
        "messages": [HumanMessage(content=QUERY)],
        "user_input": QUERY,
        "user_id": "debug@ey.com",
        "chat_id": None,
        "chat_session_id": None,
        "message_id": None,
        "input_type": "ask",
        "is_free_form": True,
        "function": [],
        "sub_function": [],
        "source_url": [],
        "start_date": "",
        "end_date": "",
        "preferred_language": "English",
        "content_type": "document",
        "requires_function_selection": False,
        "channel_type": 0,
        # Full-data-access rank so RLS doesn't blank the scoreboard query.
        "rank_code": 11,
        "rank_name": "Partner",
        "rank_info": {"rank_code": 11, "rank_name": "Partner", "rank_hierarchy": 1},
        "gui": "debug-gui",
    }

    import uuid
    config = {"configurable": {"thread_id": f"debug-sup-{uuid.uuid4().hex[:8]}"}}

    print(f"\n{'='*70}\nQUERY: {QUERY}\n{'='*70}\n")

    node_count = 0
    async for chunk in graph.astream(state, config=config, stream_mode="updates"):
        for node_name, node_output in chunk.items():
            node_count += 1
            print(f"\n--- NODE {node_count}: {node_name} ---")
            if isinstance(node_output, dict):
                for k, v in node_output.items():
                    if k == "messages":
                        print(f"  messages: [{len(v)}]")
                        continue
                    if k == "events" and isinstance(v, list):
                        print(f"  events: [{len(v)}]")
                        continue
                    if k == "ai_content" and isinstance(v, str) and len(v) > 400:
                        print(f"  ai_content: {v[:400]}...")
                        continue
                    if isinstance(v, (dict, list)):
                        try:
                            s = json.dumps(v, indent=2, default=str, ensure_ascii=False)
                        except Exception:
                            s = str(v)
                        if len(s) > 800:
                            s = s[:800] + "..."
                        print(f"  {k}: {s}")
                    else:
                        print(f"  {k}: {v}")

    print(f"\n{'='*70}\nTRACE COMPLETE -- {node_count} nodes\n{'='*70}\n")


if __name__ == "__main__":
    asyncio.run(main())
