"""LLM-judge each section in INDEX_DIR/section_index.pkl for usefulness.

Uses Azure OpenAI (creds from data_0120/.env). Streams results to JSONL so
partial progress is preserved.

Output schema (one line per section):
  {section_id, is_useful: bool, reason: str, len: int, source: "judge" | "skipped_short"}

Usage:
  python python -m pvatlas.guidelines.section_marking \\
      --section_index "$PVATLAS_INDEX_DIR/section_index.pkl" \\
      --output "$PVATLAS_INDEX_DIR/section_useful_judgments.jsonl" \\
      --model gpt-4.1-mini \\
      --concurrency 32
"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import pickle
import re
import sys
import time
from pathlib import Path

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
# Every default path hangs off one environment variable, so nothing here
# names a machine.
_INDEX_DIR = os.environ.get("PVATLAS_INDEX_DIR", ".")

log = logging.getLogger(__name__)

# Credentials come from the environment, or from a .env file that is never
# committed. See .env.template.
try:
    import dotenv
    dotenv.load_dotenv()           # reads .env from the working directory
except ImportError:
    pass

from openai import AsyncAzureOpenAI

PROMPT_TEMPLATE = """You judge whether a section from a medical/pharmacovigilance guideline contains useful clinical / PV content vs boilerplate.

Boilerplate examples to mark NOT useful: references, acknowledgements, document history, conflicts of interest, author lists, table of contents, copyright, glossary of abbreviations alone, navigation/version metadata.

Useful examples: clinical recommendations, diagnosis criteria, dosing, ADR descriptions, causality scoring, case definitions, algorithms, scoring tables (e.g. RUCAM), risk assessments, patient management guidance.

Section title: {title}
Section text (first 600 chars): {text}

Reply with ONE LINE of JSON ONLY: {{"is_useful": true|false, "reason": "<=15 words"}}"""

SKIP_THRESHOLD = 50  # text shorter than this → auto-skip (just heading)
TEXT_MAX = 600


async def judge_one(client, model, sid, sect, sem, counter, total):
    text = (sect.get("text") or "").strip()
    text_len = len(text)
    if text_len < SKIP_THRESHOLD:
        # Too short — auto-mark as not useful (just header)
        counter["skip"] += 1
        return {
            "section_id": sid,
            "is_useful": False,
            "reason": f"text too short ({text_len} chars)",
            "len": text_len,
            "source": "skipped_short",
        }

    async with sem:
        prompt = PROMPT_TEMPLATE.format(
            title=(sect.get("title") or "")[:200],
            text=text[:TEXT_MAX],
        )
        try:
            resp = await client.chat.completions.create(
                model=model,
                messages=[{"role": "user", "content": prompt}],
                max_tokens=80,
                temperature=0.0,
                timeout=60,
            )
            content = resp.choices[0].message.content or ""
            m = re.search(r"\{.*?\}", content, re.DOTALL)
            if m:
                try:
                    j = json.loads(m.group())
                    is_useful = bool(j.get("is_useful"))
                    reason = (j.get("reason") or "")[:120]
                except json.JSONDecodeError:
                    is_useful = True  # parse fail → keep
                    reason = "json parse fail"
            else:
                is_useful = True
                reason = "no json in response"
            counter["judged"] += 1
            counter["useful"] += int(is_useful)
        except Exception as e:
            counter["err"] += 1
            is_useful = True  # API error → keep (conservative)
            reason = f"api err: {type(e).__name__}"

    done = counter["judged"] + counter["skip"] + counter["err"]
    if done % 500 == 0:
        elapsed = time.time() - counter["t0"]
        rate = done / elapsed if elapsed > 0 else 0
        eta_sec = (total - done) / rate if rate > 0 else 0
        log.info(f"  [{done}/{total}] useful={counter['useful']} skip={counter['skip']} "
                 f"err={counter['err']} rate={rate:.1f}/s eta={eta_sec/60:.0f}min")

    return {
        "section_id": sid,
        "is_useful": is_useful,
        "reason": reason,
        "len": text_len,
        "source": "judge",
    }


async def main_async(args):
    log.info(f"Loading section_index: {args.section_index}")
    with open(args.section_index, "rb") as f:
        sections = pickle.load(f)
    log.info(f"  loaded {len(sections):,} sections")

    # Resume support
    already = set()
    out_path = Path(args.output)
    if out_path.exists():
        with open(out_path) as f:
            for line in f:
                try:
                    rec = json.loads(line)
                    sid = rec.get("section_id")
                    if sid is not None:
                        already.add(sid)
                except Exception:
                    pass
        log.info(f"  resume: {len(already):,} already done")

    to_do = [(sid, sect) for sid, sect in sections.items() if sid not in already]
    if not to_do:
        log.info("nothing to do — all sections already judged")
        return
    log.info(f"  judging {len(to_do):,} sections (model={args.model}, concurrency={args.concurrency})")

    client = AsyncAzureOpenAI(
        api_key=os.getenv("AZURE_OPENAI_API_KEY"),
        api_version=os.getenv("AZURE_OPENAI_API_VERSION", "2024-10-21"),
        azure_endpoint=os.getenv("AZURE_OPENAI_ENDPOINT"),
        timeout=120,
    )

    sem = asyncio.Semaphore(args.concurrency)
    counter = {"judged": 0, "skip": 0, "useful": 0, "err": 0, "t0": time.time()}

    out_dir = out_path.parent
    out_dir.mkdir(parents=True, exist_ok=True)

    # Process in chunks to avoid creating 300k task objects at once (OOM risk).
    CHUNK = 5000
    with open(out_path, "a") as f:
        for chunk_start in range(0, len(to_do), CHUNK):
            chunk = to_do[chunk_start : chunk_start + CHUNK]
            tasks = [judge_one(client, args.model, sid, sect, sem, counter, len(to_do))
                     for sid, sect in chunk]
            written_in_chunk = 0
            for fut in asyncio.as_completed(tasks):
                rec = await fut
                f.write(json.dumps(rec) + "\n")
                written_in_chunk += 1
                if written_in_chunk % 50 == 0:
                    f.flush()
            f.flush()
            log.info(f"  chunk {chunk_start//CHUNK + 1}/{(len(to_do)+CHUNK-1)//CHUNK} written ({written_in_chunk} records)")

    log.info("=" * 60)
    log.info(f"DONE: judged={counter['judged']} useful={counter['useful']} "
             f"skip={counter['skip']} err={counter['err']}")
    elapsed = time.time() - counter["t0"]
    log.info(f"elapsed: {elapsed/60:.1f} min, rate: {(counter['judged']+counter['skip'])/elapsed:.1f}/s")
    log.info(f"output: {out_path}")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--section_index",
                   default=os.path.join(_INDEX_DIR, "section_index.pkl"))
    p.add_argument("--output",
                   default=os.path.join(_INDEX_DIR, "section_useful_judgments.jsonl"))
    p.add_argument("--model", default="gpt-4.1-mini")
    p.add_argument("--concurrency", type=int, default=32)
    args = p.parse_args()
    asyncio.run(main_async(args))


if __name__ == "__main__":
    main()
