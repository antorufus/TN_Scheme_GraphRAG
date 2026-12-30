"""Crawl the requested public listing and linked detail pages; no LLM is used."""
from __future__ import annotations
import argparse, json, re, time, urllib.error, urllib.request, urllib.robotparser
from html.parser import HTMLParser
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urljoin, urlsplit, parse_qs
from model import LIST_URL, clean, source_url, enrich

UA = "TNSchemeGraphRAG/1.0 (educational; respectful single-thread crawl)"
HOSTS = {"www.tn.gov.in","tn.gov.in"}
VOID = {"area","base","br","col","embed","hr","img","input","link","meta","param","source","track","wbr"}

@dataclass
class Element:
    tag: str
    attrs: dict = field(default_factory=dict)
    children: list = field(default_factory=list)
    def nodes(self, tag):
        for child in self.children:
            if isinstance(child, Element):
                if child.tag == tag: yield child
                yield from child.nodes(tag)
    def text(self):
        if self.tag in {"script","style","noscript"}: return ""
        return clean(" ".join(x.text() if isinstance(x,Element) else x for x in self.children))

class HTMLTree(HTMLParser):
    def __init__(self, html):
        super().__init__(convert_charrefs=True)
        self.root = Element("root"); self.stack = [self.root]
        self.feed(html); self.close()
    def handle_starttag(self, tag, attrs):
        # Repair common omitted closing tags in otherwise valid table HTML.
        if tag in {"td","th"} and self.stack[-1].tag in {"td","th"}:
            self.stack.pop()
        if tag == "tr":
            while self.stack[-1].tag in {"td","th","tr"}: self.stack.pop()
        el=Element(tag,dict(attrs)); self.stack[-1].children.append(el)
        if tag not in VOID: self.stack.append(el)
    def handle_startendtag(self,tag,attrs):
        self.handle_starttag(tag,attrs)
        if tag not in VOID: self.handle_endtag(tag)
    def handle_endtag(self, tag):
        for i in range(len(self.stack)-1,0,-1):
            if self.stack[i].tag==tag:
                del self.stack[i:]; break
    def handle_data(self, data):
        self.stack[-1].children.append(data)

def allowed(url):
    p=urlsplit(url)
    return p.scheme in {"https","http"} and p.hostname in HOSTS and not p.username and not p.password

def normalize_key(key):
    return re.sub(r"[^a-z0-9]+"," ",key.casefold()).strip()

LABELS = {
    "concerned department":"department", "concerned district":"district",
    "organisation name":"organisation","organization name":"organisation",
    "scheme title name":"name","scheme title":"name","scheme name":"name",
    "associated scheme":"associated_scheme","sponsered by":"sponsor","sponsored by":"sponsor",
    "funding pattern":"funding","beneficiaries":"beneficiaries","types of benefits":"benefit_type",
    "type of benefits":"benefit_type","income":"income","age from":"age_from","age to":"age_to",
    "community":"community","how to avail":"how_to_apply","how to apply":"how_to_apply",
    "introduced on":"introduced_on","validity of the scheme":"validity","description":"description",
    "scheme type":"scheme_type","uploaded file":"attachment"
}
EMPTY={"","-","--","na","n/a","nil","not available"}

def discover(html, base_url):
    root=HTMLTree(html).root
    details=set(); pages=set()
    dep=parse_qs(urlsplit(base_url).query).get("dep_id")
    for a in root.nodes("a"):
        href=a.attrs.get("href")
        if not href: continue
        link=urljoin(base_url,href).split("#")[0]
        if not allowed(link): continue
        p=urlsplit(link)
        if p.path=="/scheme_details.php":
            try: details.add(source_url(link))
            except ValueError: pass
        elif p.path=="/scheme_list.php" and parse_qs(p.query).get("dep_id")==dep and link!=base_url:
            pages.add(link)
    return sorted(details),sorted(pages)

def parse_detail(html, url, stamp):
    root=HTMLTree(html).root; result={}; attachments=[]
    for row in root.nodes("tr"):
        cells=[c for c in row.children if isinstance(c,Element) and c.tag in {"td","th"}]
        # Several key/value pairs may appear in a single row.
        i=0
        while i<len(cells)-1:
            label=LABELS.get(normalize_key(cells[i].text()))
            if not label: i+=1; continue
            cell=cells[i+1]; value=cell.text()
            if label=="attachment":
                for link in cell.nodes("a"):
                    if link.attrs.get("href"):
                        target=urljoin(url,link.attrs["href"])
                        if allowed(target): attachments.append(target)
            elif value.casefold() not in EMPTY:
                result[label]=value
            i+=2
    # Some layouts show a label and its value in dt/dd elements.
    for dt in root.nodes("dl"):
        children=[c for c in dt.children if isinstance(c,Element)]
        for x,y in zip(children,children[1:]):
            if x.tag=="dt" and y.tag=="dd":
                label=LABELS.get(normalize_key(x.text()))
                if label and label!="attachment" and y.text().casefold() not in EMPTY:
                    result.setdefault(label,y.text())
    result.update(source_url=source_url(url),source_kind="Official government detail page (live crawl)",
                  retrieved_at=stamp,attachments=list(dict.fromkeys(attachments)))
    # Reject navigation/error pages and empty records explicitly.
    if not result.get("name") or not result.get("department") or not any(result.get(k) for k in
                ["description","funding","how_to_apply","benefit_type","beneficiaries"]):
        raise ValueError("No recognizable scheme-detail record (layout changed or page unavailable).")
    enrich(result)
    return result

class SafeRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not allowed(newurl): raise ValueError(f"Redirect outside official scope: {newurl}")
        return super().redirect_request(req,fp,code,msg,headers,newurl)

class Fetcher:
    def __init__(self, delay):
        self.delay=max(1.0,delay); self.last=0; self.opener=urllib.request.build_opener(SafeRedirect())
        self.robots={}
    def _get(self,url):
        if not allowed(url): raise ValueError("URL outside official domain")
        time.sleep(max(0,self.delay-(time.monotonic()-self.last)))
        self.last=time.monotonic()
        request=urllib.request.Request(url,headers={"User-Agent":UA,"Accept":"text/html,text/plain"})
        with self.opener.open(request,timeout=25) as response:
            if not allowed(response.geturl()): raise ValueError("Unexpected redirect")
            data=response.read(5_000_001)
            if len(data)>5_000_000: raise ValueError("HTML page exceeds 5 MB")
            return data.decode(response.headers.get_content_charset() or "utf-8",errors="replace")
    def get(self,url):
        p=urlsplit(url); origin=f"{p.scheme}://{p.netloc}"
        if origin not in self.robots:
            parser=urllib.robotparser.RobotFileParser()
            try: parser.parse(self._get(origin+"/robots.txt").splitlines())
            except urllib.error.HTTPError as exc:
                if exc.code==404: parser.parse([])
                else: raise RuntimeError(f"robots.txt returned HTTP {exc.code}; crawl stopped") from exc
            self.robots[origin]=parser
            self.delay=max(self.delay,parser.crawl_delay(UA) or parser.crawl_delay("*") or 1)
        if not self.robots[origin].can_fetch(UA,url):
            raise PermissionError("robots.txt disallows this page; crawl stopped.")
        return self._get(url)

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--output",default="data/live_schemes.json")
    p.add_argument("--limit",type=int,default=0,help="Optional maximum detail pages for a test run")
    p.add_argument("--max-list-pages",type=int,default=100)
    p.add_argument("--delay",type=float,default=1.0)
    p.add_argument("--listing-html",type=Path,help="Optional locally saved HTML of the requested listing")
    p.add_argument("--details-dir",type=Path,help="Optional offline detail HTML named <id>.html (decoded URL id)")
    args=p.parse_args()
    if args.limit<0 or args.max_list_pages<1: p.error("Invalid limits")
    if args.details_dir and not args.listing_html: p.error("--details-dir requires --listing-html")
    fetcher=Fetcher(args.delay)
    stamp=datetime.now(timezone.utc).isoformat()
    pending=[LIST_URL]; visited=set(); links=set(); failures=[]
    while pending and len(visited)<args.max_list_pages:
        url=pending.pop(0)
        if url in visited: continue
        visited.add(url)
        try:
            if args.listing_html and url==LIST_URL:
                html=args.listing_html.read_text(encoding="utf-8",errors="replace")
            elif args.details_dir:
                raise ValueError("Offline mode: additional listing page not supplied")
            else: html=fetcher.get(url)
            details,pages=discover(html,url); links.update(details)
            pending.extend(x for x in pages if x not in visited and x not in pending)
            print(f"Listing: {len(details)} detail links; {len(pages)} linked listing pages")
        except Exception as exc:
            failures.append({"url":url,"error":str(exc)})
            print(f"Listing error: {exc}")
    if pending: failures.append({"url":LIST_URL,"error":"Reached listing page cap before visiting all discovered listing pages"})
    if not links:
        print("No scheme links discovered. Existing dataset not overwritten. Try saved HTML or the starter dataset.")
        return 2
    chosen=sorted(links)[:args.limit or None]; records=[]
    for i,url in enumerate(chosen,1):
        try:
            if args.details_dir:
                identifier=parse_qs(urlsplit(url).query)["id"][0]
                # Base64 slash cannot become a local path.
                filename=identifier.replace("/","_").replace("+","-")+".html"
                html=(args.details_dir/filename).read_text(encoding="utf-8",errors="replace")
            else: html=fetcher.get(url)
            record=parse_detail(html,url,stamp)
            if args.details_dir: record["source_kind"]="Official scheme detail HTML (user-saved; save date unknown)"
            records.append(record)
            print(f"[{i}/{len(chosen)}] {record['name']}")
        except Exception as exc:
            failures.append({"url":url,"error":str(exc)}); print(f"[{i}/{len(chosen)}] Failed: {exc}")
            if isinstance(exc,PermissionError) or (isinstance(exc,urllib.error.HTTPError) and exc.code in {403,429}):
                failures.append({"url":LIST_URL,"error":"Stopped remaining detail crawl after access restriction."})
                break
    if not records:
        print("No records parsed. Existing dataset not overwritten.")
        return 2
    complete=not failures and len(records)==len(links)
    coverage=("All discoverable HTML detail links retrieved; not proof that hidden/JavaScript entries or current schemes are exhaustive."
        if complete else "Partial crawl: some discovered links were not retrieved or the crawl was limited. See failure report.")
    payload={"metadata":{"title":"Requested TN government scheme listing — "+stamp[:10],
        "coverage":coverage,"kind":"live" if not args.details_dir else "offline",
        "listing_url":LIST_URL,"retrieved_at":stamp,"listed_count":len(links),
        "successful_count":len(records),"failures":failures,"listing_pages":len(visited)},
        "records":records}
    output=Path(args.output); output.parent.mkdir(parents=True,exist_ok=True)
    tmp=output.with_suffix(output.suffix+".tmp")
    tmp.write_text(json.dumps(payload,ensure_ascii=False,indent=2)+"\n",encoding="utf-8"); tmp.replace(output)
    print(f"Saved {len(records)}/{len(links)} discovered records to {output}. Failures: {len(failures)}")
    return 0 if complete else 1

if __name__=="__main__": raise SystemExit(main())
