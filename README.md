# Tamil Nadu Scheme Explorer — Knowledge Graph RAG

A local educational GraphRAG chatbot with a Streamlit interface, Neo4j 5.x, and
Qwen via Ollama (with optional OpenAI or source-only responses).

**Original requested source:** https://www.tn.gov.in/scheme_list.php?dep_id=Mg==

## Data coverage: important

The exact listing could not be opened by the research tools on 2026-12-30.
This is **not a completed extraction of that listing**. The bundled JSON is a
starter snapshot of 12 distinct indexed detail pages from the official
Tamil Nadu government portal, all labeled Agriculture - Farmers Welfare
Department on their indexed records. The exact listing's department and
membership could not be independently confirmed. The summaries are
paraphrases of the indexed page fields, not an assertion that the schemes
are currently active. Some portal rates and terminology may be historical.

Every starter record contains its official detail-page URL, source kind,
retrieval date/limitation, title, department, funding terms, beneficiary type,
description, application route and other fields where available. Missing
eligibility, validity and income values remain unknown rather than inferred.

When you run the crawler against the exact listing on your Mac, it creates a
separate snapshot of the actual discovered detail pages, including the number
of links discovered, successes, failures, and whether the crawl was limited.
If the site is inaccessible or returns no recognizable records, the crawler
will not fabricate records or overwrite an existing dataset. It does not
bypass robots.txt, access restrictions, CAPTCHAs, or site security.

Attachments are captured as official links when present, but their PDF/other
file contents are not extracted in this version. JavaScript-generated or
unlinked pagination may require manually saved HTML or a future site-specific
adapter. A successful crawl covers discoverable static HTML links, not
necessarily the entire current government scheme catalogue.

## 1. Prerequisites

- macOS, Python 3.10 or newer (tested for syntax and offline units on 3.12)
- A running Neo4j 5.x database (Neo4j Desktop, Docker, or Aura)
- Ollama and a local Qwen model if you want generative answers
- Internet access to the government portal for the live crawl

You can reuse the Neo4j database from your earlier GraphRAG project.
All node labels have a TN prefix so existing Company, Application, and
OperatingSystem nodes are left untouched. The importer doesn't delete data.

### Install the Python packages

Unzip the project and open this folder in VS Code or Terminal:

```bash
cd TN_Scheme_GraphRAG
python3 -m venv .graphenv
source .graphenv/bin/activate
python -m pip install -r requirements.txt
cp .env.example .env
```

If you use your existing GraphRAG environment instead, activate it, install
the requirements, and do not create a second environment.

Edit **.env** with your Neo4j URI, username, password and database. For
Neo4j Desktop, the default local URI is often `bolt://localhost:7687`.
Use the URI shown by your own database.

Don't check the .env file into Git.

### Choose an answer model

For local Qwen, use the model name that is actually installed:

```bash
ollama list
```

Then set `OLLAMA_MODEL` in .env to the exact name. Ollama must be running
(`ollama serve`, or the macOS Ollama app). The shipped model name is only a
default example; no model download is required if yours is already installed.
The configured Ollama endpoint receives the question and retrieved public
records. Default is localhost.

Alternatively, set `LLM_PROVIDER=none` for source-only responses. This works
without an LLM. Or explicitly configure `LLM_PROVIDER=openai`, an OpenAI API key,
and a model in .env. OpenAI API usage may be billed separately, and questions
and retrieved evidence will be sent to that API. Never enter personal,
financial or identity information into the chatbot.

## 2. Start with the supplied verified starter snapshot

With Neo4j running and .env configured:

```bash
python build_graph.py
streamlit run app.py
```

Open the local URL shown by Streamlit, normally http://localhost:8501.
The sidebar labels the selected dataset as a partial starter.

Try:

- Which schemes mention maize farmers in Coimbatore?
- What is the funding for distribution of gypsum?
- How do I apply? (after the gypsum question)
- Which schemes offer subsidies to pulses farmers?
- Which schemes mention women farmers?
- How many scheme records are in this snapshot?
- What is the annual revenue of IBM? (should abstain without evidence)

There are three tabs: chat, browse schemes (district/crop/benefit filters),
and graph schema. Expand **Retrieval trace** to inspect the entity plan,
parameterized Cypher and graph rows, or **Official sources & evidence**
for the individual government links.

## 3. Crawl your exact listing and import the resulting snapshot

The crawler uses only Python's standard library, makes sequential HTTP
requests, respects declared crawler restrictions, and follows official
detail links and visible same-department pagination.

Start with a small test:

```bash
python crawl_schemes.py --limit 5 --output data/live_test.json
```

A limited/partial crawl exits with status 1 but writes the successful records.
Status 2 means there was no usable data. Review the report before ingesting.

Full discoverable listing:

```bash
python crawl_schemes.py --output data/live_schemes.json
python build_graph.py --input data/live_schemes.json
streamlit run app.py
```

The app chooses the newest non-starter dataset first. You can switch between
snapshots using the sidebar. The starter remains separate, even if detail
pages overlap.

The snapshot is content-addressed. Re-importing the same JSON is idempotent;
a new crawl creates a new snapshot instead of deleting an older one.

### If the portal cannot be fetched automatically

Open the provided URL on your own Mac in the normal browser. If accessible,
save the listing as HTML and the relevant detail pages as HTML. Do not bypass
any access restrictions. Do not save any private account or personal data.

```bash
python crawl_schemes.py --listing-html listing.html --details-dir saved_details \
  --output data/live_schemes.json
```

The offline detail HTML must be named with the decoded `id` query parameter
(e.g., `OTAw.html`); replace slash with underscore and plus with hyphen in the
filename if present. The crawler will flag missing linked pages or missing
pagination instead of assuming it read the full listing. If you provide only
`--listing-html` it will still try to fetch linked details online.

Inspect the dataset before importing. A change to the government's HTML
field labels or dynamic navigation may require updating `parse_detail()` or
`discover()` in crawl_schemes.py.

## 4. Knowledge Graph architecture

```mermaid
flowchart LR
    P[Official list page] --> C[Crawler and field parser]
    C --> J[JSON dataset and coverage report]
    J --> G[Neo4j graph]
    U[Streamlit question] --> E[Entity linker and query planner]
    E -->|Parameterized Cypher| G
    G --> R[Scheme + related entities + official sources]
    R --> L[Qwen / optional OpenAI]
    L --> A[Grounded response and cited sources]
    R --> A
```

Schema:

| Node label | Purpose |
|---|---|
| TNDataset | Immutable data snapshot and crawl coverage |
| TNScheme | One official detail record within a snapshot |
| TNDepartment | Administrating department |
| TNBeneficiary | Beneficiary field from source |
| TNBenefitType | Recorded subsidy, grant, incentive, etc. |
| TNCrop | Explicitly mentioned crop |
| TNDistrict | Explicitly mentioned district |
| TNGroup | Explicitly mentioned demographic or farming group |
| TNSponsor | Sponsoring authority |
| TNApplicationRoute | Listed application process or office |
| TNAssociatedScheme | Associated scheme text, when provided |
| TNSource | Official detail URL |

```
(TNDataset)-[:HAS_SCHEME]->(TNScheme)
(TNScheme)-[:ADMINISTERED_BY]->(TNDepartment)
(TNScheme)-[:TARGETS]->(TNBeneficiary)
(TNScheme)-[:PROVIDES]->(TNBenefitType)
(TNScheme)-[:MENTIONS_CROP]->(TNCrop)
(TNScheme)-[:MENTIONS_DISTRICT]->(TNDistrict)
(TNScheme)-[:MENTIONS_GROUP]->(TNGroup)
(TNScheme)-[:SPONSORED_BY]->(TNSponsor)
(TNScheme)-[:APPLY_THROUGH]->(TNApplicationRoute)
(TNScheme)-[:ASSOCIATED_WITH]->(TNAssociatedScheme)
(TNScheme)-[:DOCUMENTED_BY]->(TNSource)
```

Funding caps, age/income/community fields, descriptive information and
timestamps are properties of the scheme record. District, group and crop
edges indicate explicit mentions; they do **not** guarantee eligibility.
The entity extractor uses transparent dictionaries of English names and
aliases. For government pages in other languages or unusual spellings it
needs extension.

## 5. How GraphRAG retrieval works

1. Load the selected snapshot's graph vocabulary.
2. Link crop, district, benefit type, beneficiary or group names mentioned
   in the question to graph entities.
3. For remaining keywords, use Neo4j full-text search to locate scheme nodes
   (lexical entity linking, not vector search). For ordinary queries the
   remaining terms are ANDed; explicit comparisons use OR.
4. Use relationship-aware Cypher conditions to match the same scheme to
   the requested entities; retrieve its connected nodes and source.
5. Provide only retrieved records to the LLM, plus strict grounding and
   citation instructions. No evidence → no answer. Source-only formatting
   handles model failure or invalid citation numbers.
6. Show the actual query, parameters, match count, connected entities,
   coverage and official links in the Streamlit UI.

This is Knowledge Graph RAG, with full-text linking to identify entry
nodes, not vector database RAG. The answer LLM does not generate arbitrary
Cypher; parameterized query templates keep user input out of query syntax.
This is intentionally different from unrestricted text-to-Cypher generation.
The database is accessed using read routing in the app. For production,
separate importer and read-only application credentials are advisable.

For manual practice, see `cypher_examples.cypher`. The app can answer
English queries with local Qwen; retrieval currently uses English entity
aliases and lexical matching rather than multilingual semantic search.
Complex eligibility rules, numeric filtering, document extraction, and
multi-turn natural-language resolution would be future improvements.

## 6. Files

| File | Purpose |
|---|---|
| app.py | Streamlit interface, chat and graph visualization |
| crawl_schemes.py | Listing discovery and scheme detail extraction |
| model.py | Dataset validation and deterministic entity extraction |
| graph_store.py | Neo4j schema, ingestion and safe graph retrieval |
| build_graph.py | Command-line graph importer |
| rag.py | Entity plan, retrieval, LLM response and no-evidence guard |
| data/official_seed.json | 12 source-linked starter records |
| cypher_examples.cypher | Example Cypher for Neo4j Browser |
| tests/test_project.py | 13 offline tests |
| .env.example, requirements.txt | Configuration and dependencies |

## 7. Verification and limitations

```bash
python -m unittest discover -s tests -v
python -m compileall -q .
```

The offline tests cover dataset integrity, field parsing, official URL
validation, link deduplication, graph entity normalization, multi-hop
retrieval plans, query parameterization, follow-up planning, count planning,
source-only response formatting and abstention without evidence.

The preparation environment did not have Neo4j, Streamlit or Ollama installed,
so a live database/import/UI/LLM integration test was not possible here.
The exact listing was not reachable, so the live parser was tested against
representative table HTML rather than a fresh copy of that exact page.
The application is a functional learning project, not a production or
official government service. LLM output still needs human review; citations
are range-checked, not a guarantee that every generated claim is correct.
For current agricultural schemes, cross-check the department's Agrisnet portal:
https://www.tnagrisnet.tn.gov.in/home/schemes/en?dept=A

## References

- Neo4j 5 full-text indexes: https://neo4j.com/docs/cypher-manual/5/indexes/semantic-indexes/full-text-indexes/
- Neo4j Python driver: https://neo4j.com/docs/api/python-driver/current/
- Streamlit chat elements: https://docs.streamlit.io/develop/api-reference/chat
- Ollama API chat: https://docs.ollama.com/api/chat
- Every starter record's official government detail page is listed inside
  data/official_seed.json; the chatbot also exposes these links.
