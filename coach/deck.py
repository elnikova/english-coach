"""One file with the cards in it, for a phone with no server to talk to.

The app itself works offline through a service worker, but a browser only
registers one on https — on a plain http address it refuses, and no amount of
code here changes that. So this is the other way round: instead of the phone
caching the app, the app hands the phone a single page with the cards already
inside it. Saved to the phone, it opens from the Files app with everything
switched off, aeroplane mode included.

Nothing is recorded here: it cannot reach the vocabulary, so it does not
pretend to. It is for going through the cards, and that is all.
"""

import html
import json
from datetime import date

PAGE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<title>{title}</title>
<style>
  :root {{
    --bg: #faf8ff; --panel: #fff; --ink: #1b1726; --muted: #6b6480;
    --line: #e7e1f4; --accent: #6d4aff;
  }}
  @media (prefers-color-scheme: dark) {{
    :root {{
      --bg: #141220; --panel: #1d1a2b; --ink: #f2effa; --muted: #a09ab5;
      --line: #2c2740; --accent: #a68cff;
    }}
  }}
  * {{ box-sizing: border-box; -webkit-tap-highlight-color: transparent; }}
  body {{
    margin: 0; background: var(--bg); color: var(--ink);
    font: 17px/1.5 -apple-system, "Segoe UI", Roboto, system-ui, sans-serif;
    display: flex; flex-direction: column; min-height: 100vh;
    min-height: 100dvh; padding: env(safe-area-inset-top) 0 env(safe-area-inset-bottom);
  }}
  header {{
    padding: 14px 16px 10px; display: flex; align-items: baseline;
    justify-content: space-between; gap: 12px;
  }}
  h1 {{ font-size: 17px; margin: 0; font-weight: 650; }}
  .count {{ color: var(--muted); font-size: 14px; font-variant-numeric: tabular-nums; }}
  main {{ flex: 1; display: flex; align-items: center; padding: 0 16px; }}
  .card {{
    background: var(--panel); border: 1px solid var(--line); border-radius: 18px;
    padding: 26px 20px; width: 100%; text-align: center;
  }}
  .term {{ font-size: 27px; font-weight: 650; line-height: 1.25; }}
  .ipa {{ color: var(--muted); margin-top: 6px; font-size: 15px; }}
  .pos {{ color: var(--muted); margin-top: 10px; font-size: 13px; text-transform: uppercase;
         letter-spacing: .06em; }}
  .answer {{ margin-top: 20px; border-top: 1px solid var(--line); padding-top: 18px;
             text-align: left; }}
  .answer.hidden {{ display: none; }}
  .translation {{ font-size: 21px; font-weight: 600; text-align: center; }}
  .definition {{ color: var(--muted); margin-top: 10px; text-align: center; font-size: 15px; }}
  .examples {{ margin-top: 18px; display: grid; gap: 12px; }}
  .example {{ border-left: 3px solid var(--line); padding-left: 12px; }}
  .example .uk {{ color: var(--muted); font-size: 15px; }}
  .more {{ margin-top: 16px; font-size: 14px; }}
  .more-label {{ color: var(--muted); font-size: 12px; text-transform: uppercase;
                letter-spacing: .06em; }}
  .rel {{ margin-top: 6px; display: grid; gap: 4px; }}
  .rel-pos, .rel-uk {{ color: var(--muted); }}
  footer {{ padding: 12px 16px 18px; display: grid; gap: 10px; }}
  .row {{ display: flex; gap: 10px; }}
  button {{
    flex: 1; font: inherit; font-weight: 600; padding: 15px 10px; border-radius: 14px;
    border: 1px solid var(--line); background: var(--panel); color: var(--ink);
    cursor: pointer; min-height: 52px;
  }}
  button.main {{ background: var(--accent); border-color: var(--accent); color: #fff; }}
  button:disabled {{ opacity: .4; }}
  .note {{ color: var(--muted); font-size: 12.5px; text-align: center; }}
</style>
</head>
<body>
<header><h1>{title}</h1><span class="count" id="count"></span></header>
<main><div class="card" id="card"></div></main>
<footer>
  <div class="row">
    <button id="show" class="main">Show answer</button>
  </div>
  <div class="row">
    <button id="prev">← Back</button>
    <button id="shuffle">Shuffle</button>
    <button id="next">Next →</button>
  </div>
  <div class="note">Saved on {made}. Nothing you do here is recorded —
    it is a copy, not the app.</div>
</footer>
<script>
const CARDS = {cards};
let order = CARDS.map((_, i) => i), at = 0, open = false;

const el = (tag, cls, text) => {{
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  if (text != null) node.textContent = text;
  return node;
}};

function draw() {{
  const card = CARDS[order[at]] || {{term: 'No cards in this deck'}};
  const box = document.getElementById('card');
  box.replaceChildren();
  box.appendChild(el('div', 'term', card.term));
  if (card.transcription) box.appendChild(el('div', 'ipa', card.transcription));
  if (card.part_of_speech) box.appendChild(el('div', 'pos', card.part_of_speech));

  const answer = el('div', 'answer' + (open ? '' : ' hidden'));
  if (card.translation) answer.appendChild(el('div', 'translation', card.translation));
  if (card.definition) answer.appendChild(el('div', 'definition', card.definition));
  const examples = el('div', 'examples');
  for (const example of card.examples || []) {{
    const one = el('div', 'example');
    one.appendChild(el('div', 'en', example.en || ''));
    if (example.uk) one.appendChild(el('div', 'uk', example.uk));
    examples.appendChild(one);
  }}
  if ((card.examples || []).length) answer.appendChild(examples);
  for (const [key, label] of [['family', 'Word family'], ['synonyms', 'Synonyms']]) {{
    const items = card[key] || [];
    if (!items.length) continue;
    const block = el('div', 'more');
    block.appendChild(el('div', 'more-label', label));
    const list = el('div', 'rel');
    for (const rel of items) {{
      const one = el('div', 'rel-one');
      one.appendChild(el('b', null, rel.term));
      if (rel.pos) one.appendChild(el('span', 'rel-pos', ' ' + rel.pos));
      if (rel.uk) one.appendChild(el('span', 'rel-uk', ' — ' + rel.uk));
      list.appendChild(one);
    }}
    block.appendChild(list);
    answer.appendChild(block);
  }}
  box.appendChild(answer);

  document.getElementById('count').textContent = (at + 1) + ' of ' + CARDS.length;
  document.getElementById('show').textContent = open ? 'Hide answer' : 'Show answer';
  document.getElementById('prev').disabled = at === 0;
  document.getElementById('next').disabled = at >= CARDS.length - 1;
  try {{ localStorage.setItem('deck-at', String(at)); }} catch (e) {{}}
}}

function go(step) {{
  at = Math.min(Math.max(at + step, 0), CARDS.length - 1);
  open = false;
  draw();
  window.scrollTo(0, 0);
}}

document.getElementById('show').onclick = () => {{ open = !open; draw(); }};
document.getElementById('next').onclick = () => go(1);
document.getElementById('prev').onclick = () => go(-1);
document.getElementById('shuffle').onclick = () => {{
  for (let i = order.length - 1; i > 0; i--) {{
    const j = Math.floor(Math.random() * (i + 1));
    [order[i], order[j]] = [order[j], order[i]];
  }}
  at = 0; open = false; draw();
}};
document.addEventListener('keydown', (e) => {{
  if (e.key === ' ' || e.key === 'Enter') {{ e.preventDefault(); open = !open; draw(); }}
  if (e.key === 'ArrowRight') go(1);
  if (e.key === 'ArrowLeft') go(-1);
}});

// Carry on where you left off, if this phone has been through the deck before
try {{
  const kept = Number(localStorage.getItem('deck-at'));
  if (kept > 0 && kept < CARDS.length) at = kept;
}} catch (e) {{}}
draw();
</script>
</body>
</html>
"""


def _related(items) -> list[dict]:
    """Word family and synonyms are objects, not words: {term, part_of_speech, …}."""
    out = []
    for item in items or []:
        if isinstance(item, dict) and item.get("term"):
            out.append({"term": str(item["term"]),
                        "pos": str(item.get("part_of_speech") or ""),
                        "uk": str(item.get("translation_uk") or "")})
        elif isinstance(item, str) and item.strip():
            out.append({"term": item.strip(), "pos": "", "uk": ""})
    return out


def render(words: list[dict], title: str = "English Coach deck") -> bytes:
    """Build the one-file deck. Everything it needs is inside it."""
    cards = [{
        "term": word.get("term", ""),
        "transcription": word.get("transcription", ""),
        "part_of_speech": word.get("part_of_speech", ""),
        "translation": word.get("translation", ""),
        "definition": word.get("definition", ""),
        "examples": [e for e in (word.get("examples") or []) if isinstance(e, dict)][:3],
        "family": _related(word.get("family"))[:6],
        "synonyms": _related(word.get("synonyms"))[:6],
    } for word in words]
    # </script> inside the data would end the block early
    data = json.dumps(cards, ensure_ascii=False).replace("</", "<\\/")
    page = PAGE.format(title=html.escape(title), cards=data, made=date.today().isoformat())
    return page.encode("utf-8")
