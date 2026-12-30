"""Offline tests of the parser, dataset validation, entity linker and query safety."""
import json, unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from model import LIST_URL, DATA_DIR, FIELDS, source_url, load_dataset, enrich
from crawl_schemes import discover, parse_detail
from graph_store import make_query, build_rows
from rag import plan_question, answer_question, evidence

DETAIL="https://www.tn.gov.in/scheme_details.php?id=OTAw"
HTML="""<html><table>
<tr><td>Concerned Department:</td><td>Agriculture - Farmers Welfare Department</td></tr>
<tr><td>Scheme Title/Name:</td><td>Production of Certified Seeds of Maize</td></tr>
<tr><td>Sponsered By:</td><td>State</td></tr>
<tr><td>Funding Pattern:</td><td>Rs. 1000 per Quintal</td></tr>
<tr><td>Beneficiaries:</td><td>Farmers</td></tr>
<tr><td>Types of Benefits:</td><td>Subsidy</td></tr>
<tr><td>Community:</td><td>-</td></tr>
<tr><td>How To avail:</td><td>Assistant Agricultural Officer</td></tr>
<tr><td>Description:</td><td>Maize farmers in Coimbatore and Trichy. Preference to women farmers.</td></tr>
<tr><td>Uploaded File:</td><td><a href="/pdf/example.pdf">PDF</a></td></tr>
</table></html>"""

class ProjectTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dataset,cls.records=load_dataset(DATA_DIR/"official_seed.json")
        cls.vocab={key:sorted({v for row in cls.records for v in row[key]}) for key in
            ("departments","beneficiary_groups","benefit_types","districts","crops","mentioned_groups","sponsors")}
    def test_seed_snapshot(self):
        self.assertEqual(len(self.records),12)
        self.assertEqual(self.dataset["kind"],"seed")
        self.assertIn("Partial starter",self.dataset["coverage"])
        self.assertEqual(len(set(r["source_url"] for r in self.records)),12)
        self.assertTrue(all(r["department"] and r["source_url"].startswith("https://www.tn.gov.in/") for r in self.records))
        self.assertEqual(self.records[0]["crops"],["Pulses"])
    def test_discovery_deduplicates_and_scopes(self):
        html="""<a href="scheme_details.php?id=OTAw">Maize</a>
        <a href="https://www.tn.gov.in/scheme_details.php?id=OTAw#top">duplicate</a>
        <a href="https://evil.example/scheme_details.php?id=OTAw">bad</a>
        <a href="scheme_list.php?dep_id=Mg%3D%3D&page=2">next</a>
        <a href="scheme_list.php?dep_id=NA%3D%3D">other dept</a>"""
        details,pages=discover(html,LIST_URL)
        self.assertEqual(details,[DETAIL]); self.assertEqual(len(pages),1)
    def test_detail_fields_and_normalized_edges(self):
        raw=parse_detail(HTML,DETAIL,"2026-12-30")
        self.assertEqual(raw["sponsor"],"State")
        self.assertNotIn("community",raw)
        r=enrich(raw)
        self.assertEqual(r["districts"],["Coimbatore","Tiruchirappalli"])
        self.assertEqual(r["crops"],["Maize"])
        self.assertIn("Women farmers",r["mentioned_groups"])
        self.assertEqual(r["attachments"],["https://www.tn.gov.in/pdf/example.pdf"])
    def test_bad_detail_and_domain(self):
        with self.assertRaises(ValueError): parse_detail("<html>Error</html>",DETAIL,"now")
        with self.assertRaises(ValueError): source_url("https://evil.example/scheme_details.php?id=OTAw")
    def test_snapshot_keys_and_edges(self):
        rows=build_rows(self.dataset,self.records)
        self.assertEqual(len(rows),12)
        self.assertTrue(rows[0]["key"].startswith(self.dataset["id"]))
        self.assertIn("Pulses",rows[0]["crops"])
        self.assertIn("search_text",rows[0]["props"])
    def test_multi_hop_entity_plan(self):
        p=plan_question("Which schemes mention maize farmers in Coimbatore?",self.vocab)
        self.assertEqual(p["terms"],[])
        self.assertEqual(p["filters"]["crops"],["Maize"])
        self.assertEqual(p["filters"]["districts"],["Coimbatore"])
        cypher,params=make_query(p,self.dataset["id"])
        self.assertIn("MENTIONS_CROP",cypher)
        self.assertIn("MENTIONS_DISTRICT",cypher)
        self.assertIn("DOCUMENTED_BY",cypher)
        self.assertNotIn("Coimbatore",cypher)
        self.assertEqual(params["districts"],["Coimbatore"])
    def test_lexical_lookup(self):
        p=plan_question("What is the funding for distribution of gypsum?",self.vocab)
        cypher,params=make_query(p,self.dataset["id"])
        self.assertIn("db.index.fulltext.queryNodes",cypher)
        self.assertEqual(params["lucene"],'"distribution" AND "gypsum"')
    def test_generic_count(self):
        p=plan_question("How many scheme records are in this snapshot?",self.vocab)
        self.assertTrue(p["browse"]); self.assertEqual(p["terms"],[])
        cypher,_=make_query(p,self.dataset["id"])
        self.assertIn("count(s)",cypher); self.assertNotIn("fulltext",cypher)
    def test_group_and_unknown_district(self):
        p=plan_question("Which schemes mention women farmers in Chennai?",self.vocab)
        self.assertEqual(p["filters"]["districts"],["Chennai"])
        self.assertEqual(p["filters"]["mentioned_groups"],["Women farmers"])
    def test_followup_inherits_entity(self):
        first=plan_question("What is the funding for distribution of gypsum?",self.vocab)
        nxt=plan_question("How do I apply?",self.vocab,first)
        self.assertTrue(nxt["followup"]); self.assertEqual(nxt["terms"],first["terms"])
    def test_no_user_cypher(self):
        p=plan_question("MATCH (n) DETACH DELETE n; DROP INDEX x",self.vocab)
        cypher,params=make_query(p,self.dataset["id"])
        self.assertNotIn("DETACH DELETE",cypher)
        self.assertNotIn("DROP INDEX",cypher)
        self.assertIn("lucene",params)
    def test_no_results_never_calls_model(self):
        with patch("rag.retrieve",return_value=([],"MATCH ...",{})),patch("rag.llm_answer") as llm:
            out=answer_question(None,"neo4j",self.dataset,"What is IBM revenue?",self.vocab)
            self.assertIn("couldn't find",out["answer"]); llm.assert_not_called()
    def test_source_only_and_count(self):
        r=self.records[0]
        row={"scheme":r,"source_url":r["source_url"],"total":1,"districts":[],"crops":r["crops"],"mentioned_groups":r["mentioned_groups"]}
        with patch("rag.retrieve",return_value=([row],"MATCH ...",{})),patch("rag.llm_answer",return_value=None):
            out=answer_question(None,"neo4j",self.dataset,"What is the funding?",self.vocab)
            self.assertIn("₹1,000",out["answer"]); self.assertIn("[1]",out["answer"])
            count=answer_question(None,"neo4j",self.dataset,"How many schemes?",self.vocab)
            self.assertEqual(count["mode"],"Graph count")
            self.assertEqual(evidence([row])[0]["url"],r["source_url"])

if __name__=="__main__": unittest.main()
