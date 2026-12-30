"""Load a validated snapshot into Neo4j. Re-running is idempotent."""
from pathlib import Path
import argparse
from graph_store import connect,ingest
from model import DATA_DIR

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--input",type=Path,default=DATA_DIR/"official_seed.json")
    args=p.parse_args()
    driver,db=connect()
    try:
        result=ingest(driver,db,args.input)
        print(f"Loaded {result['count']} scheme nodes into dataset {result['id']}.")
        print(result["coverage"])
        print("Existing unrelated Neo4j nodes were not deleted.")
    finally: driver.close()

if __name__=="__main__": main()
