"""Neo4j 5.x schema, snapshot ingestion, and read-only graph traversal."""
from __future__ import annotations
import os, json, re
from model import RELATIONS, FIELDS, load_dataset, norm

def connect():
    from dotenv import load_dotenv
    from neo4j import GraphDatabase
    load_dotenv()
    uri=os.getenv("NEO4J_URI","bolt://localhost:7687")
    user=os.getenv("NEO4J_USER","neo4j")
    pwd=os.getenv("NEO4J_PASSWORD")
    if not pwd or pwd=="change-me": raise ValueError("Set NEO4J_PASSWORD in .env.")
    driver=GraphDatabase.driver(uri,auth=(user,pwd),connection_timeout=10,
                                connection_acquisition_timeout=15)
    try: driver.verify_connectivity()
    except Exception:
        driver.close(); raise
    return driver,os.getenv("NEO4J_DATABASE","neo4j")

def setup(driver,database):
    labels=["TNScheme","TNDataset","TNSource",*[x[0] for x in RELATIONS.values()]]
    for label in labels:
        key={"TNScheme":"key","TNDataset":"id","TNSource":"url"}.get(label,"name")
        driver.execute_query(f"CREATE CONSTRAINT {label.lower()}_unique IF NOT EXISTS FOR (n:{label}) REQUIRE n.{key} IS UNIQUE",database_=database)
    driver.execute_query("""CREATE FULLTEXT INDEX tn_scheme_text IF NOT EXISTS
       FOR (s:TNScheme) ON EACH [s.name, s.search_text]""",database_=database)
    driver.execute_query("CALL db.awaitIndexes(120)",database_=database)

def build_rows(dataset,records):
    rows=[]
    for record in records:
        data={k:record[k] for k in (*FIELDS,"source_url","source_kind","retrieved_at","attachments")}
        data["search_text"]=" ".join(str(record[k]) for k in FIELDS if record[k])
        data["dataset_id"]=dataset["id"]
        rows.append({"key":dataset["id"]+"|"+record["source_url"],"props":data,
                     "url":record["source_url"],**{key:record[key] for key in RELATIONS}})
    return rows

def ingest(driver,database,path):
    dataset,records=load_dataset(path); rows=build_rows(dataset,records)
    setup(driver,database)
    meta={k:v for k,v in dataset.items() if isinstance(v,(str,int,float,bool)) or v is None}
    meta["failures_json"]=json.dumps(dataset.get("failures",[]),ensure_ascii=False)
    def write(tx):
        tx.run("MERGE (d:TNDataset {id:$id}) SET d += $meta",id=dataset["id"],meta=meta).consume()
        tx.run("""MATCH (d:TNDataset {id:$id})
           UNWIND $rows AS row
           MERGE (s:TNScheme {key:row.key}) SET s += row.props
           MERGE (d)-[:HAS_SCHEME]->(s)
           MERGE (source:TNSource {url:row.url})
           MERGE (s)-[:DOCUMENTED_BY]->(source)
           """,id=dataset["id"],rows=rows).consume()
        for field,(label,rel) in RELATIONS.items():
            # Field, label and relationship come only from the fixed Python schema.
            tx.run(f"""UNWIND $rows AS row
                MATCH (s:TNScheme {{key:row.key}})
                UNWIND row.{field} AS name
                MERGE (n:{label} {{name:name}})
                MERGE (s)-[:{rel}]->(n)""",rows=rows).consume()
    with driver.session(database=database) as session:
        session.execute_write(write)
    return dataset

def read(driver,db,query,params=None):
    from neo4j import Query
    records,_,_=driver.execute_query(Query(query,timeout=20),parameters_=params or {},
                                      database_=db,routing_="r")
    return [r.data() for r in records]

def datasets(driver, db):
    return read(driver, db, """
        MATCH (d:TNDataset)
        OPTIONAL MATCH (d)-[:HAS_SCHEME]->(s:TNScheme)

        WITH d, count(s) AS actual_count

        RETURN properties(d) AS dataset, actual_count

        ORDER BY CASE WHEN dataset.kind = 'seed'
                      THEN 1 ELSE 0 END,
                 dataset.retrieved_at DESC
    """)

def vocabulary(driver,db,dataset_id):
    result={}
    for field,(label,rel) in RELATIONS.items():
        if field not in FILTERS: continue
        entries=read(driver,db,f"""MATCH (:TNDataset {{id:$dataset}})-[:HAS_SCHEME]->(:TNScheme)-[:{rel}]->(n:{label})
               RETURN DISTINCT n.name AS name ORDER BY name""",{"dataset":dataset_id})
        result[field]=[r["name"] for r in entries]
    return result

FILTERS=("departments","beneficiary_groups","benefit_types","districts","crops","mentioned_groups","sponsors")
RETURN_FIELDS=",\n       ".join(f"[(s)-[:{rel}]->(n:{label}) | n.name] AS {field}" for field,(label,rel) in RELATIONS.items())

def make_query(plan,dataset_id,limit=8):
    # All user values are parameters. No model-generated Cypher is executed.
    filters=plan.get("filters",{}); params={"dataset":dataset_id,"limit":min(max(1,int(limit)),100)}
    conditions=[]
    for field in FILTERS:
        chosen=filters.get(field,[])
        if chosen:
            label,rel=RELATIONS[field]
            conditions.append(f"EXISTS {{ MATCH (s)-[:{rel}]->(n:{label}) WHERE n.name IN ${field} }}")
            params[field]=chosen
    terms=plan.get("terms",[])
    if terms:
        # Terms are strictly sanitized by planner; double-quote each to avoid Lucene syntax injection.
        safe=[t for t in terms if re.fullmatch(r"[\w]+",t,flags=re.UNICODE)]
        if not safe: return None,{}
        joiner=" OR " if plan.get("query_mode")=="OR" else " AND "
        params["lucene"]=joiner.join('"'+t+'"' for t in safe[:16])
        query="""CALL db.index.fulltext.queryNodes('tn_scheme_text', $lucene) YIELD node, score
WITH node AS s, score
MATCH (d:TNDataset {id:$dataset})-[:HAS_SCHEME]->(s:TNScheme)"""
    elif conditions or plan.get("browse"):
        query="""MATCH (d:TNDataset {id:$dataset})-[:HAS_SCHEME]->(s:TNScheme)
WITH s, 1.0 AS score"""
    else: return None,{}
    if conditions: query+="\nWHERE "+"\n  AND ".join(conditions)
    query+="""\nWITH s, score ORDER BY score DESC, s.name, s.key
WITH collect({node:s,score:score})[..$limit] AS hits, count(s) AS total
UNWIND hits AS hit
WITH hit.node AS s, hit.score AS score, total
MATCH (s)-[:DOCUMENTED_BY]->(source:TNSource)
RETURN s{.*} AS scheme, source.url AS source_url, score, total,
       """+RETURN_FIELDS+"\nORDER BY score DESC, scheme.name, scheme.key"
    return query,params

def retrieve(driver,db,dataset_id,plan,limit=8):
    query,params=make_query(plan,dataset_id,limit)
    if not query: return [],"",{}
    return read(driver,db,query,params),query,params
