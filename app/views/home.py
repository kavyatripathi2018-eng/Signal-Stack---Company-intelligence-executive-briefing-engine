"""Welcome page: what Signal Stack is, how it works, and a way in."""
from html import escape

import streamlit as st
from sqlmodel import select, func

from app.common import _init, companies, icon
from core.analysis import ranked_signals
from core.db import session
from db.models import Brief, Item, Signal, Source

_init()

# --------------------------------------------------------------------------- data (all real, from the DB)
comps = companies()
with session() as s:
    n_src = s.exec(select(func.count()).select_from(Source).where(Source.status == "approved")).one()
    n_items = s.exec(select(func.count()).select_from(Item).where(Item.title.not_like("[baseline]%"))).one()
    n_sig = s.exec(select(func.count()).select_from(Signal)).one()
    latest = s.exec(select(Brief).order_by(Brief.id.desc())).first()
    n_brief = s.exec(select(func.count()).select_from(Brief)).one()

preview_html = ""
if latest:
    comp_name = next((c.name for c in comps if c.id == latest.company_id), "")
    rows = ranked_signals(latest.company_id, limit=3)
    tone = {"opportunity": ("Opportunity", "ok"), "threat": ("Risk", "bad"), "neutral": ("Watch", "mid")}
    items = ""
    for sig, item, src in rows:
        label, cls = tone.get(sig.impact_type, ("Watch", "mid"))
        text = escape((sig.what_happened or item.title)[:118]) + ("…" if len(sig.what_happened or item.title) > 118 else "")
        items += (f'<div class="pv-row"><div class="pv-meta"><span class="pill {cls}">{label}</span>'
                  f'<span class="pv-cat">{escape(item.category.title())}</span>'
                  f'<span class="pv-score">Score {sig.final_score:.0f}</span></div>'
                  f'<div class="pv-text">{text}</div></div>')
    if items:
        preview_html = (f'<div class="pv"><div class="pv-head"><div><div class="pv-k">Monday Brief</div>'
                        f'<div class="pv-t">{escape(comp_name)}</div></div>'
                        f'<div class="pv-date">{latest.created_at:%d %b %Y}</div></div>'
                        f'<div class="pv-sub">Top ranked signals</div>{items}'
                        f'<div class="pv-foot">{icon("link", 14)} Every item cites its source</div></div>')

# --------------------------------------------------------------------------- styles
st.markdown("""<style>

.hero {position: relative; overflow: hidden; border-radius: 22px; padding: 3.2rem 3rem;
       background: radial-gradient(1200px 420px at 85% -10%, rgba(99,102,241,.45), transparent 60%),
                   radial-gradient(800px 380px at -10% 120%, rgba(14,165,233,.30), transparent 60%),
                   linear-gradient(160deg, #0b1220 0%, #111a33 100%);
       color: #e8ecf6; display: grid; grid-template-columns: repeat(auto-fit, minmax(330px, 1fr)); gap: 2.6rem;
       align-items: center;}
.hero:after {content: ""; position: absolute; inset: 0; pointer-events: none;
       background-image: linear-gradient(rgba(255,255,255,.035) 1px, transparent 1px),
                         linear-gradient(90deg, rgba(255,255,255,.035) 1px, transparent 1px);
       background-size: 32px 32px; mask-image: linear-gradient(180deg, #000 0%, transparent 85%);}
.hero > * {position: relative; z-index: 1;}
.eyebrow {display: inline-flex; align-items: center; gap: .5rem; padding: .32rem .8rem; border-radius: 999px;
          font-size: .78rem; font-weight: 600; letter-spacing: .04em; color: #c7d2fe; white-space: nowrap;
          background: rgba(99,102,241,.16); border: 1px solid rgba(129,140,248,.35);}
.eyebrow .dot {width: 7px; height: 7px; border-radius: 50%; background: #34d399; box-shadow: 0 0 0 3px rgba(52,211,153,.2);}
.hero h1 {color: #fff !important; font-size: clamp(2rem, 3.4vw, 2.9rem) !important; line-height: 1.08 !important;
          font-weight: 750 !important; letter-spacing: -.02em; margin: 1.1rem 0 .9rem 0 !important; padding: 0 !important;}
.hero h1 .grad {background: linear-gradient(90deg, #93c5fd, #c4b5fd); -webkit-background-clip: text;
                background-clip: text; color: transparent;}
.hero p.lead {font-size: 1.08rem; line-height: 1.65; color: #b6c0d8; margin: 0 0 1.8rem 0; max-width: 560px;}
.cta {display: flex; gap: .75rem; flex-wrap: wrap;}
.cta a {display: inline-flex; align-items: center; gap: .5rem; padding: .78rem 1.25rem; border-radius: 10px;
        font-weight: 600; font-size: .95rem; text-decoration: none !important; transition: all .15s ease;}
.cta a.primary {background: #fff; color: #0b1220 !important;}
.cta a.primary:hover {background: #e0e7ff; transform: translateY(-1px);}
.cta a.ghost {color: #e8ecf6 !important; border: 1px solid rgba(255,255,255,.22);}
.cta a.ghost:hover {background: rgba(255,255,255,.08);}
.brand {display: flex; align-items: center; gap: .6rem; font-weight: 700; font-size: 1rem; color: #fff;
        letter-spacing: .01em; margin-bottom: 1.4rem;}
.brand .logo {width: 34px; height: 34px; border-radius: 9px; display: grid; place-items: center;
              background: linear-gradient(135deg, #6366f1, #0ea5e9); color: #fff;}
.brand .sub {font-weight: 500; color: #8b97b5; font-size: .85rem;}

.pv {background: rgba(255,255,255,.06); border: 1px solid rgba(255,255,255,.12); border-radius: 16px;
      padding: 1.25rem 1.25rem 1rem; backdrop-filter: blur(6px); box-shadow: 0 20px 50px rgba(0,0,0,.35);}
.pv-head {display: flex; justify-content: space-between; align-items: flex-start; margin-bottom: .9rem;}
.pv-k {font-size: .72rem; text-transform: uppercase; letter-spacing: .1em; color: #8b97b5; font-weight: 700;}
.pv-t {font-size: 1.15rem; font-weight: 700; color: #fff;}
.pv-date {font-size: .78rem; color: #8b97b5; padding-top: .2rem; white-space: nowrap; margin-left: 1rem;}
.pv-sub {font-size: .75rem; color: #8b97b5; margin-bottom: .45rem; font-weight: 600;}
.pv-row {padding: .7rem 0; border-top: 1px solid rgba(255,255,255,.09);}
.pv-meta {display: flex; align-items: center; gap: .5rem; margin-bottom: .3rem;}
.pv-cat {font-size: .75rem; color: #8b97b5;}
.pv-score {margin-left: auto; font-size: .75rem; font-weight: 700; color: #c7d2fe; font-variant-numeric: tabular-nums;}
.pv-text {font-size: .88rem; line-height: 1.45; color: #dbe2f1;}
.pv-foot {display: flex; align-items: center; gap: .4rem; margin-top: .5rem; padding-top: .7rem;
          border-top: 1px solid rgba(255,255,255,.09); font-size: .76rem; color: #8b97b5;}
.pill {font-size: .68rem; font-weight: 700; padding: .14rem .5rem; border-radius: 999px; letter-spacing: .02em;}
.pill.ok {background: rgba(52,211,153,.16); color: #6ee7b7;}
.pill.bad {background: rgba(248,113,113,.16); color: #fca5a5;}
.pill.mid {background: rgba(251,191,36,.16); color: #fcd34d;}

.stats {display: grid; grid-template-columns: repeat(auto-fit, minmax(112px, 1fr)); gap: .7rem; margin: 1.2rem 0 0;}
.stat {padding: 1.05rem 1.25rem; border-radius: 14px; border: 1px solid rgba(128,128,128,.22);
       background: rgba(128,128,128,.035);}
.stat .v {font-size: 1.6rem; font-weight: 750; letter-spacing: -.02em; font-variant-numeric: tabular-nums;}
.stat .l {font-size: .8rem; opacity: .65; margin-top: .1rem;}

.sec {margin: 3.2rem 0 1.3rem;}
.sec .k {font-size: .75rem; font-weight: 700; letter-spacing: .12em; text-transform: uppercase; color: #6366f1;}
.sec h2 {font-size: 1.85rem !important; font-weight: 720 !important; letter-spacing: -.015em;
         margin: .35rem 0 .35rem 0 !important; padding: 0 !important;}
.sec p {opacity: .7; margin: 0; max-width: 680px; font-size: 1rem;}

.steps {display: grid; grid-template-columns: repeat(auto-fit, minmax(175px, 1fr)); gap: 1.4rem 1.2rem;}
.step {position: relative; padding-top: .2rem;}
.step .num {width: 42px; height: 42px; border-radius: 12px; display: grid; place-items: center;
            background: rgba(99,102,241,.12); color: #6366f1; border: 1px solid rgba(99,102,241,.28);
            margin-bottom: .9rem; position: relative; z-index: 1;}
.step .t {font-weight: 680; font-size: 1rem; margin-bottom: .3rem;}
.step .t span {opacity: .45; font-weight: 600; margin-right: .35rem; font-variant-numeric: tabular-nums;}
.step .d {font-size: .88rem; opacity: .72; line-height: 1.5;}

.grid3 {display: grid; grid-template-columns: repeat(auto-fit, minmax(250px, 1fr)); gap: 1rem;}
.card {border: 1px solid rgba(128,128,128,.22); border-radius: 16px; padding: 1.35rem 1.35rem 1.25rem;
       background: rgba(128,128,128,.035); transition: border-color .15s ease, transform .15s ease;}
.card:hover {border-color: rgba(99,102,241,.55); transform: translateY(-2px);}
.card .ic {width: 38px; height: 38px; border-radius: 10px; display: grid; place-items: center; margin-bottom: .9rem;
           background: linear-gradient(135deg, rgba(99,102,241,.16), rgba(14,165,233,.16)); color: #6366f1;}
.card .t {font-weight: 680; font-size: 1.02rem; margin-bottom: .35rem;}
.card .d {font-size: .9rem; opacity: .72; line-height: 1.55;}

.trust {display: grid; grid-template-columns: repeat(auto-fit, minmax(230px, 1fr)); gap: 1rem; margin-top: 2.6rem; padding: 1.4rem 1.5rem;
        border-radius: 16px; border: 1px solid rgba(128,128,128,.22);}
.trust .it {display: flex; gap: .8rem; align-items: flex-start;}
.trust .it .ic {color: #10b981; flex: none; margin-top: .1rem;}
.trust .it b {display: block; font-size: .95rem; margin-bottom: .15rem;}
.trust .it span {font-size: .85rem; opacity: .7; line-height: 1.45;}
.foot {text-align: center; font-size: .8rem; opacity: .5; margin: 2.2rem 0 1rem;}

@media (max-width: 700px) {.hero {padding: 2.2rem 1.5rem;}}
</style>""", unsafe_allow_html=True)

# --------------------------------------------------------------------------- hero
second = ('<a class="ghost" href="brief" target="_self">View latest brief</a>' if latest
          else '<a class="ghost" href="#how-it-works" target="_self">How it works</a>')
st.markdown(f"""<div class="hero">
<div>
  <div class="brand"><div class="logo">{icon("radar", 19)}</div>
    <div>Signal Stack <span class="sub">· Company Intelligence Engine</span></div></div>
  <span class="eyebrow"><span class="dot"></span>Weekly executive intelligence</span>
  <h1>Know what changed in your market <span class="grad">before Monday's meeting.</span></h1>
  <p class="lead">Signal Stack learns your company from its website and a short founder interview,
  monitors the customers, competitors, market and internal sources that matter, and turns them into a
  ranked, fully cited executive brief every week.</p>
  <div class="cta"><a class="primary" href="setup" target="_self">Get started {icon("arrow", 16)}</a>{second}</div>
</div>
<div>{preview_html}</div>
</div>""", unsafe_allow_html=True)

st.markdown(f"""<div class="stats">
<div class="stat"><div class="v">{len(comps)}</div><div class="l">Companies monitored</div></div>
<div class="stat"><div class="v">{n_src}</div><div class="l">Approved sources</div></div>
<div class="stat"><div class="v">{n_items}</div><div class="l">Records collected</div></div>
<div class="stat"><div class="v">{n_sig}</div><div class="l">Signals analysed</div></div>
<div class="stat"><div class="v">{n_brief}</div><div class="l">Briefs generated</div></div>
</div>""", unsafe_allow_html=True)

# --------------------------------------------------------------------------- how it works
steps = [("search", "Research", "Profile the company from its website, keeping verified facts apart from assumptions."),
         ("chat", "Interview", "Ten adaptive questions capture priorities, customers and risks the web can't reveal."),
         ("layers", "Build the stack", "Discover, verify and score sources across four categories, each with a reason."),
         ("radar", "Monitor", "Crawl politely, cluster events and rank them by relevance, impact and urgency."),
         ("doc", "Brief", "Deliver a cited Monday Brief with opportunities, risks and owned actions.")]
st.markdown('<div class="sec" id="how-it-works"><div class="k">How it works</div><h2>From a website to a weekly brief</h2>'
            '<p>Five stages, run once at setup and then automatically on a schedule.</p></div>'
            '<div class="steps">' + "".join(
                f'<div class="step"><div class="num">{icon(ic)}</div><div class="t"><span>0{i}</span>{t}</div>'
                f'<div class="d">{d}</div></div>' for i, (ic, t, d) in enumerate(steps, 1)) + "</div>",
            unsafe_allow_html=True)

# --------------------------------------------------------------------------- capabilities
feats = [("shield", "Verified research", "Every profile fact links to the page it came from; inferences are marked as assumptions."),
         ("layers", "Curated Signal Stack", "Five to ten verified competitors plus customer, market and internal sources, each justified."),
         ("scale", "Evidence vs interpretation", "What happened is stored apart from why it matters, so analysis never rewrites the facts."),
         ("rank", "Transparent ranking", "Relevance, impact, urgency, credibility, recency and novelty, with every score explained."),
         ("pulse", "Self-maintaining", "Monthly audits flag dead, noisy or duplicate sources and suggest better ones."),
         ("doc", "Board-ready output", "Ten-section brief with a source appendix, exportable as Markdown or email-ready HTML.")]
st.markdown('<div class="sec"><div class="k">Capabilities</div><h2>Built for decisions, not dashboards</h2>'
            '<p>Designed so a founder can trust every line, and trace it back to the evidence.</p></div>'
            '<div class="grid3">' + "".join(
                f'<div class="card"><div class="ic">{icon(ic)}</div><div class="t">{t}</div><div class="d">{d}</div></div>'
                for ic, t, d in feats) + "</div>", unsafe_allow_html=True)

st.markdown(f"""<div class="trust">
<div class="it"><div class="ic">{icon("leaf")}</div><div><b>Free tools only</b>
<span>Groq and Gemini free tiers, DuckDuckGo, public RSS feeds and SQLite.</span></div></div>
<div class="it"><div class="ic">{icon("robot")}</div><div><b>Polite by design</b>
<span>Honours robots.txt, identifies itself, and paces requests per site.</span></div></div>
<div class="it"><div class="ic">{icon("shield")}</div><div><b>Nothing fabricated</b>
<span>Every claim is cited; proposals are never presented as done deals.</span></div></div>
</div>
<div class="foot">Signal Stack · Company Intelligence &amp; Executive Briefing Engine</div>""",
            unsafe_allow_html=True)
