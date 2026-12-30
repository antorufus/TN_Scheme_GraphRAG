"""Streamlit entry point. Run: streamlit run app.py"""
from __future__ import annotations
import json, os
import streamlit as st
from dotenv import load_dotenv
from graph_store import connect,datasets,vocabulary,retrieve
from rag import answer_question
from model import RELATIONS

load_dotenv()
st.set_page_config(page_title="TN Scheme Explorer",page_icon="🌱",layout="wide")

# Minimal styling; native Streamlit controls remain accessible.
st.markdown("""
<style>
.block-container {padding-top: 2.1rem; max-width: 1120px;}
[data-testid="stSidebar"] {border-right:1px solid #dce5e0;}
div[data-testid="stMetric"] {background:#fff; border:1px solid #dce5e0;
 border-radius:14px; padding:16px;}
</style>
""",unsafe_allow_html=True)
st.title("Tamil Nadu Scheme Explorer")
st.caption("Government scheme search • Neo4j Knowledge Graph RAG • Independent learning project")

@st.cache_resource(show_spinner=False)
def get_graph():
    return connect()

try:
    driver,db=get_graph()
    options=datasets(driver,db)
except Exception as exc:
    st.error("Could not connect to Neo4j. Start your database and check .env.")
    st.code("cp .env.example .env\n# edit .env with your Neo4j password\npython build_graph.py\nstreamlit run app.py",language="bash")
    st.caption(f"Connection error: {type(exc).__name__}")
    st.stop()

if not options:
    st.info("No TN scheme snapshots are loaded. Load the bundled starter dataset first.")
    st.code("python build_graph.py",language="bash")
    if st.button("Refresh database"): st.rerun()
    st.stop()

snapshots={x["dataset"]["id"]:dict(x["dataset"],count=x["actual_count"]) for x in options}
with st.sidebar:
    st.header("Knowledge base")
    chosen=st.selectbox("Snapshot",list(snapshots),
        format_func=lambda x:snapshots[x]["title"])
    dataset=snapshots[chosen]
    st.metric("Scheme records",dataset["count"])
    st.caption("Imported: "+str(dataset.get("retrieved_at","Unknown")))
    st.caption(dataset["coverage"])
    if dataset.get("listed_count") is not None:
        st.caption(f"{dataset['count']} / {dataset['listed_count']} discoverable listing links loaded")
    failures=json.loads(dataset.get("failures_json","[]"))
    if failures:
        with st.expander(f"Crawl issues ({len(failures)})"):
            st.json(failures)
    st.link_button("Official source listing",dataset["listing_url"])
    st.divider()
    st.subheader("Answer engine")
    provider=os.getenv("LLM_PROVIDER","ollama").lower()
    model=os.getenv("OLLAMA_MODEL","qwen2.5:7b") if provider=="ollama" else os.getenv("OPENAI_MODEL","gpt-4.1-mini")
    st.caption("Source-only" if provider=="none" else f"{provider.upper()} · {model}")
    if provider=="openai": st.caption("Questions and retrieved public records are sent to the configured OpenAI API. Do not enter personal identifiers.")
    elif provider=="ollama": st.caption("Defaults to local Ollama. The configured endpoint receives the question and retrieved records.")
    limit=st.slider("Maximum retrieved records",3,30,8,help="Graph filters and keyword linking determine which records enter the LLM context.")
    show_trace=st.checkbox("Display Cypher & graph context",value=True)
    if st.button("Clear chat",use_container_width=True):
        st.session_state.pop("messages_"+chosen,None)
        st.session_state.pop("plan_"+chosen,None)
        st.rerun()
    if st.button("Refresh database",use_container_width=True): st.rerun()

try: vocab=vocabulary(driver,db,chosen)
except Exception:
    st.error("Graph metadata could not be retrieved. Re-run build_graph.py or check Neo4j.")
    st.stop()

if dataset.get("kind")=="seed":
    st.warning("Starter snapshot: 12 official indexed detail pages. The original listing could not be verified during preparation. Current availability is not established.")
else:
    st.info(dataset["coverage"])
st.caption("For information only. Confirm current eligibility, scheme status, amounts and application requirements with the responsible department. Do not enter Aadhaar, bank details or other personal information.")

@st.cache_data(show_spinner=False)
def schema_dot():
    return """digraph G {
    graph [rankdir=LR, bgcolor="transparent", fontname="Arial", nodesep=.25, ranksep=.7];
    node [shape=box, style="rounded,filled", fillcolor="#EAF4EF", color="#8DAF9F", fontname="Arial", fontsize=10];
    edge [fontname="Arial", fontsize=9, color="#547E6C"];
    Dataset [fillcolor="#DBE9E2"]; Scheme [fillcolor="#187D62", fontcolor="white", color="#187D62"];
    Source [fillcolor="#F6E8CE"];
    Dataset -> Scheme [label="HAS_SCHEME"];
    Scheme -> Department [label="ADMINISTERED_BY"];
    Scheme -> Beneficiary [label="TARGETS"];
    Scheme -> BenefitType [label="PROVIDES"];
    Scheme -> District [label="MENTIONS_DISTRICT"];
    Scheme -> Crop [label="MENTIONS_CROP"];
    Scheme -> Group [label="MENTIONS_GROUP"];
    Scheme -> Sponsor [label="SPONSORED_BY"];
    Scheme -> ApplicationRoute [label="APPLY_THROUGH"];
    Scheme -> AssociatedScheme [label="ASSOCIATED_WITH"];
    Scheme -> Source [label="DOCUMENTED_BY"];
    }"""

def dot_quote(text):
    return json.dumps(str(text).replace("\n"," "),ensure_ascii=False)
def evidence_dot(row):
    scheme=row["scheme"]
    lines=['digraph G {','graph [rankdir=LR, bgcolor="transparent", nodesep=.2];',
           'node [shape=box, style="rounded,filled", fillcolor="#EAF4EF", color="#8DAF9F", fontname="Arial", fontsize=10];',
           'edge [fontname="Arial", fontsize=9, color="#547E6C"];',
           's [label='+dot_quote(scheme["name"])+', fillcolor="#187D62",fontcolor="white"];']
    counter=0
    for field,(_,rel) in RELATIONS.items():
        for val in row.get(field,[])[:5]:
            n=f"n{counter}"; counter+=1
            label=str(val)
            if len(label)>90: label=label[:87]+"..."
            lines.append(n+" [label="+dot_quote(label)+"];")
            lines.append("s -> "+n+" [label="+dot_quote(rel)+"];")
    lines.append('source [label="Official detail page",fillcolor="#F6E8CE"];')
    lines.append('s -> source [label="DOCUMENTED_BY"];}')
    return "\n".join(lines)

def render_result(msg):
    st.markdown(msg["answer"])
    st.caption("Answer mode: "+msg["mode"])
    rows=msg.get("rows",[])
    if rows:
        total=rows[0]["total"]
        st.caption(f"Retrieved {len(rows)} of {total} graph matches. Sources may describe older scheme provisions.")
        with st.expander("Official sources & evidence",expanded=False):
            for i,row in enumerate(rows,1):
                s=row["scheme"]
                st.markdown(f"**[{i}] {s['name']}**")
                st.markdown(f"[Official scheme detail]({row['source_url']})")
                st.caption(s.get("source_kind","")+" · "+s.get("retrieved_at",""))
                for label,key in (("Funding","funding"),("Beneficiaries","beneficiaries"),("Description","description"),("Application","how_to_apply")):
                    if s.get(key): st.markdown(f"**{label}:** {s[key]}")
                if i<len(rows): st.divider()
        with st.expander("Knowledge graph • first retrieved scheme"):
            st.graphviz_chart(evidence_dot(rows[0]),use_container_width=True)
            if len(rows[0].get("districts",[]))>5: st.caption("Diagram shows at most five entities per relationship; see full context below.")
    if show_trace:
        with st.expander("Retrieval trace: entity plan, Cypher, parameters, results"):
            st.json(msg.get("plan",{}))
            if msg.get("cypher"): st.code(msg["cypher"],language="cypher")
            st.json(msg.get("params",{}))
            if rows:
                st.json([{**r,"scheme":{k:v for k,v in r["scheme"].items() if k!="search_text"}} for r in rows])

chat,explore,schema=st.tabs(["Ask a question","Browse schemes","Knowledge graph"])
messages_key="messages_"+chosen
plan_key="plan_"+chosen
with chat:
    st.session_state.setdefault(messages_key,[])
    messages=st.session_state[messages_key]
    if not messages:
        st.subheader("What would you like to know?")
        st.caption("Ask about government benefits, crop-specific schemes, application routes or funding amounts.")
        examples=["Which schemes mention maize farmers in Coimbatore?",
                  "What is the funding for distribution of gypsum?",
                  "Which schemes mention women farmers?",
                  "How many scheme records are in this snapshot?"] if dataset.get("kind")=="seed" else [
                  "List all schemes","Which schemes offer subsidies?","How many schemes are in this snapshot?"]
        cols=st.columns(2)
        for i,example in enumerate(examples):
            if cols[i%2].button(example,key=f"example_{chosen}_{i}",use_container_width=True):
                st.session_state["pending_"+chosen]=example
    for item in messages:
        with st.chat_message(item["role"]):
            if item["role"]=="user": st.markdown(item["content"])
            else: render_result(item)
    question=st.chat_input("Ask about a scheme, benefit, crop or district")
    question=question or st.session_state.pop("pending_"+chosen,None)
    if question and question.strip():
        question=question.strip()[:2000]
        messages.append({"role":"user","content":question})
        with st.chat_message("user"): st.markdown(question)
        with st.chat_message("assistant"):
            with st.spinner("Linking entities and retrieving the graph…"):
                try:
                    result=answer_question(driver,db,dataset,question,vocab,st.session_state.get(plan_key),limit)
                    if result["rows"]: st.session_state[plan_key]=result["plan"]
                except Exception as exc:
                    result={"answer":"The graph query failed. Check Neo4j connectivity and run the graph builder to ensure the indexes exist.",
                            "rows":[],"mode":type(exc).__name__,"plan":{},"cypher":"","params":{}}
                result["role"]="assistant"
                messages.append(result)
            render_result(result)

with explore:
    st.subheader("Browse the imported records")
    filters={}
    cols=st.columns(3)
    for col,field,label in zip(cols,["districts","crops","benefit_types"],["District mentioned","Crop mentioned","Benefit type"]):
        selected=col.multiselect(label,vocab.get(field,[]))
        if selected: filters[field]=selected
    try:
        catalog,query,params=retrieve(driver,db,chosen,{"filters":filters,"terms":[],"browse":True},100)
        if catalog:
            st.caption(f"Showing {len(catalog)} of {catalog[0]['total']} matching rows (maximum 100).")
            st.dataframe([{"Scheme":r["scheme"]["name"],"Benefit":r["scheme"].get("benefit_type",""),
                           "Funding as listed":r["scheme"].get("funding",""),
                           "Crops mentioned":", ".join(r.get("crops",[])),
                           "Official source":r["source_url"]} for r in catalog],
                           hide_index=True,use_container_width=True,
                           column_config={"Official source":st.column_config.LinkColumn("Official source")})
            selected=st.selectbox("Explore record",range(len(catalog)),format_func=lambda i:catalog[i]["scheme"]["name"])
            row=catalog[selected]; s=row["scheme"]
            st.markdown(f"**{s['name']}**")
            st.markdown(s.get("description") or "Description not stated.")
            st.markdown("**Application route:** "+(s.get("how_to_apply") or "Not stated."))
            st.link_button("Read official record",row["source_url"])
            st.graphviz_chart(evidence_dot(row),use_container_width=True)
        else: st.info("No records match these filters.")
    except Exception: st.error("Unable to browse the graph.")

with schema:
    st.subheader("Graph schema")
    st.caption("Nodes in Neo4j are prefixed TN to avoid collisions with your existing GraphRAG learning project.")
    st.graphviz_chart(schema_dot(),use_container_width=True)
    st.markdown("""**Retrieval flow:** Question → entity linker → parameterized Cypher → connected scheme nodes and source evidence → Qwen (or optional OpenAI) → cited answer.

The graph links a scheme to its department, intended beneficiaries, benefit type, sponsor, mentioned districts/crops/groups, application route and official source. A district/crop/group mention is not a definitive eligibility rule. Blank fields remain unknown.""")
    st.code("""MATCH (d:TNDataset)-[:HAS_SCHEME]->(s:TNScheme)
MATCH (s)-[:MENTIONS_CROP]->(c:TNCrop {name:'Maize'})
MATCH (s)-[:MENTIONS_DISTRICT]->(place:TNDistrict {name:'Coimbatore'})
MATCH (s)-[:DOCUMENTED_BY]->(src:TNSource)
RETURN d.title, s.name, s.funding, src.url""",language="cypher")
