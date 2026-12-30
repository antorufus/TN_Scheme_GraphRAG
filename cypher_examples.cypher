// Run these individually in Neo4j Browser after importing a snapshot.

// 1. Snapshot metadata and count
MATCH (d:TNDataset)-[:HAS_SCHEME]->(s:TNScheme)
RETURN d.id AS snapshot, d.title AS title, count(s) AS records;

// 2. Graph view
MATCH p=(d:TNDataset)-[:HAS_SCHEME]->(s:TNScheme)-[:PROVIDES|ADMINISTERED_BY|TARGETS|MENTIONS_CROP|MENTIONS_DISTRICT|DOCUMENTED_BY]->(n)
RETURN p LIMIT 50;

// 3. Multi-hop retrieval: maize + Coimbatore
MATCH (d:TNDataset)-[:HAS_SCHEME]->(s:TNScheme)
MATCH (s)-[:MENTIONS_CROP]->(:TNCrop {name:'Maize'})
MATCH (s)-[:MENTIONS_DISTRICT]->(:TNDistrict {name:'Coimbatore'})
MATCH (s)-[:DOCUMENTED_BY]->(src:TNSource)
RETURN d.title AS snapshot, s.name AS scheme, s.funding AS funding, src.url AS source;

// 4. Compare subsidies for pulses
MATCH (d:TNDataset)-[:HAS_SCHEME]->(s:TNScheme)
MATCH (s)-[:MENTIONS_CROP]->(:TNCrop {name:'Pulses'})
MATCH (s)-[:PROVIDES]->(:TNBenefitType {name:'Subsidy'})
RETURN d.title, s.name, s.funding, s.how_to_apply;

// 5. Find explicit references to women farmers (not guaranteed eligibility)
MATCH (d:TNDataset)-[:HAS_SCHEME]->(s:TNScheme)
MATCH (s)-[:MENTIONS_GROUP]->(:TNGroup {name:'Women farmers'})
RETURN d.title, s.name, s.description;

// 6. Full-text search, then trace official source
CALL db.index.fulltext.queryNodes('tn_scheme_text','gypsum') YIELD node,score
MATCH (d:TNDataset)-[:HAS_SCHEME]->(node)-[:DOCUMENTED_BY]->(src:TNSource)
RETURN d.title,node.name,node.funding,src.url,score ORDER BY score DESC;
