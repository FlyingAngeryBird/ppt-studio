"""Isolated HTTP server and fixture builders for P0 integration tests."""

import importlib
import json
import os
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path
from unittest.mock import patch
from xml.etree import ElementTree as ET
from xml.sax.saxutils import escape


STUDIO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(STUDIO))


class P0Harness(unittest.TestCase):
    def setUp(self):
        temporary = STUDIO / ".test-tmp"
        temporary.mkdir(exist_ok=True)
        self.tmp = tempfile.TemporaryDirectory(dir=temporary)
        self.root = Path(self.tmp.name)
        self.env = patch.dict(os.environ, {
            "PPT_STUDIO_DB":str(self.root / "db"),
            "PPT_STUDIO_QUOTA_DB":str(self.root / "model-quota.sqlite"),
            "PPT_STUDIO_JOBS_DIR":str(self.root / "jobs"),
            "PPT_STUDIO_PROJECTS_DIR":str(self.root / "master/projects"),
            "PPT_STUDIO_TEMPLATES_DIR":str(self.root / "master/templates"),
        })
        self.env.start()
        import store
        import server
        if store._CONN:
            store._CONN.close()
        importlib.reload(store)
        self.s = importlib.reload(server)
        self.s.PM_ROOT = self.root / "master"
        self.s.INPUTS = self.s.PM_ROOT / "inputs"
        self.gate = threading.Event()
        self.gate.set()
        self.started = []
        self.fail_next_produce = False
        self.real_engine_run = self.s.engine.run
        self.fake = patch.object(self.s.engine,"run",self.run_engine)
        self.fake.start()
        self.init()

    def init(self):
        self.s.init_runtime()
        self.http = self.s.ThreadingHTTPServer(("127.0.0.1",0), self.s.Handler)
        self.thread = threading.Thread(target=self.http.serve_forever,kwargs={"poll_interval":.03})
        self.thread.start()

    def stop(self):
        self.gate.set()
        self.s.QUEUE.stop()
        deadline = time.monotonic() + 3
        while self.s.QUEUE.stats()["running"] and time.monotonic() < deadline:
            time.sleep(.01)
        self.http.shutdown()
        self.http.server_close()
        self.thread.join()

    def tearDown(self):
        self.stop()
        self.fake.stop()
        if self.s.store._CONN:
            self.s.store._CONN.close()
            self.s.store._CONN = None
        self.env.stop()
        self.tmp.cleanup()
        try:
            (STUDIO / ".test-tmp").rmdir()
        except OSError:
            pass

    def req(self,path, method="GET", data=None):
        if isinstance(data,dict):
            data=json.dumps(data).encode()
        req=urllib.request.Request(f"http://127.0.0.1:{self.http.server_port}"+path,data=data,method=method)
        try:
            response=urllib.request.urlopen(req,timeout=3)
        except urllib.error.HTTPError as exc:
            response=exc
        with response:
            body=response.read()
            return response.status, json.loads(body) if "json" in response.headers.get("Content-Type","") else body

    def task(self,prompt="示例",**data):
        status, result=self.req("/api/jobs","POST",{"prompt":prompt,**data})
        self.assertEqual(status,201,result)
        return result["id"]

    def wait(self,jid, desired=("done","failed","cancelled"), *, timeout=3):
        deadline=time.monotonic()+timeout
        while time.monotonic()<deadline:
            status,job=self.req("/api/jobs/"+jid)
            if status == 200 and job["state"] in desired:
                return job
            time.sleep(.015)
        self.fail(f"任务没有进入 {desired}: {job}")

    def upload(self,name,body=b"example"):
        status, obj=self.req("/api/uploads?name="+urllib.parse.quote(name),"POST",body)
        self.assertEqual(status,201,obj)
        return obj["path"]

    def create_deck(self,workspace,text,pages=1,base=None,canvas=None):
        project=(base or self.s.PROJECTS)/workspace
        (project/"svg_output").mkdir(parents=True,exist_ok=True)
        (project/"exports").mkdir(exist_ok=True)
        dest=project/"exports/结果.pptx"
        names = self.s.delivery
        with zipfile.ZipFile(STUDIO/"tests/fixtures/minimal.pptx") as source:
            parts = {member: source.read(member) for member in source.namelist()}
        manifest = "ppt/presentation.xml"
        rels = "ppt/_rels/presentation.xml.rels"
        types = "[Content_Types].xml"
        original_slide = "ppt/slides/slide1.xml"
        original_relationship = "ppt/slides/_rels/slide1.xml.rels"
        presentation = ET.fromstring(parts[manifest])
        width, height = canvas or (1280, 720)
        if canvas:
            size = presentation.find(f"{{{names.PRESENTATION_NS[0]}}}sldSz")
            size.set("cx", str(width * 9525))
            size.set("cy", str(height * 9525))
        relationships = ET.fromstring(parts[rels])
        content_types = ET.fromstring(parts[types])
        roster = presentation.find(f"{{{names.PRESENTATION_NS[0]}}}sldIdLst")
        document_rel = names.DOCUMENT_RELS[0]
        slide_type = f"{document_rel}/slide"
        for relation in list(relationships):
            if relation.get("Type") == slide_type:
                relationships.remove(relation)
        for override in list(content_types):
            if override.get("ContentType") == names.SLIDE_TYPE:
                content_types.remove(override)
        roster.clear()
        slide_source = parts[original_slide]
        for i in range(pages):
            part = f"ppt/slides/slide{i+1}.xml"
            rid = f"rIdStudio{i+1}"
            ET.SubElement(roster, f"{{{names.PRESENTATION_NS[0]}}}sldId",
                          {"id":str(256+i), f"{{{document_rel}}}id":rid})
            ET.SubElement(relationships, f"{{{names.PACKAGE_RELS}}}Relationship",
                          {"Id":rid,"Type":slide_type,"Target":f"slides/slide{i+1}.xml"})
            ET.SubElement(content_types, f"{{{names.CONTENT_TYPES}}}Override",
                          {"PartName":"/"+part,"ContentType":names.SLIDE_TYPE})
            parts[part] = slide_source.replace(b"STUDIO_FIXTURE_TEXT",escape(text).encode())
            parts[f"ppt/slides/_rels/slide{i+1}.xml.rels"] = parts[original_relationship]
            (project/f"svg_output/{i:02}.svg").write_text(
                f"<svg xmlns='http://www.w3.org/2000/svg' width='{width}' height='{height}'><text y='20'>{escape(text)}</text></svg>")
        for filename, root in ((manifest,presentation),(rels,relationships),(types,content_types)):
            parts[filename] = ET.tostring(root,encoding="utf-8",xml_declaration=True)
        with zipfile.ZipFile(dest,"w",zipfile.ZIP_DEFLATED) as archive:
            for filename, body in parts.items():
                archive.writestr(filename,body)
        return str(dest.relative_to(self.s.ROOT))

    def register(self,tid,index=True,registered_id=None,base=None):
        folder=(base or self.s.TEMPLATES)/"local/layouts"/tid
        (folder/"templates").mkdir(parents=True,exist_ok=True)
        (folder/"templates/design_spec.md").write_text(f"---\nkind: layout\nlayout_id: {tid}\n---\n")
        (folder/"templates/01_content.svg").write_text(
            "<svg xmlns='http://www.w3.org/2000/svg' width='1280' height='720'/>")
        if index:
            f=folder.parent/"layouts_index.json"
            entries=json.loads(f.read_text()) if f.exists() else {}
            entries[registered_id or tid]={"summary":"测试版式","canvas_format":"ppt169","page_count":1}
            f.write_text(json.dumps(entries))
        return os.path.relpath(folder,self.s.PM_ROOT)

    def run_engine(self,job,emit,cancel):
        self.started.append(job["id"])
        self.gate.wait(2)
        if cancel.is_set():
            return
        if job["prompt"] == "空交付":
            emit({"state":"done"})
        elif job["prompt"] == "错挂":
            emit({"state":"done","artifacts":{"pptx":self.other}})
        elif job.get("agentPhase") in self.s.PLANNING:
            emit({"state":"done","sessionId":"session_"+job["id"],"message":"方案已就绪","approvalReady":True})
        elif job["mode"] == "extract":
            path=self.register(job["templateId"],index=job["prompt"]!="无索引",
                               registered_id="错误ID" if job["prompt"]=="错索引" else None)
            emit({"state":"done","artifacts":{"templates":[path]}})
        elif job.get("agentPhase") == "produce" and self.fail_next_produce:
            self.fail_next_produce = False
            emit({"state":"done"})
        elif job["prompt"] == "坏清单":
            artifact = self.create_deck(job["workspace"],"错误引用")
            self.mutate_artifact(artifact,"ppt/_rels/presentation.xml.rels",
                                 lambda body:body.replace(b"slides/slide1.xml",b"slides/absent.xml"))
            emit({"state":"done","artifacts":{"pptx":artifact}})
        elif job["prompt"] == "不改旧版":
            emit({"state":"done"})
        else:
            text = "测试"
            if job["sources"]:
                source = self.s.PM_ROOT/job["sources"][0]
                if job["mode"] == "beautify":
                    with zipfile.ZipFile(source) as before:
                        slide = ET.fromstring(before.read("ppt/slides/slide1.xml"))
                        text = slide.find(".//{http://schemas.openxmlformats.org/drawingml/2006/main}t").text
                else:
                    text = source.read_text()
            artifact=self.create_deck(job["workspace"],text,job["targetPages"] or 1,canvas=self.s._requested_canvas(job))
            emit({"state":"done","artifacts":{"pptx":artifact}})

    def stage_test_deck(self, jid, pages, workspace=None):
        workspace = workspace or jid
        base = self.s.JOBS / jid / "run/projects"
        output = self.create_deck(workspace, "已验证的内容", pages, base=base)
        verified = self.s.delivery.presentation(self.s.ROOT, workspace, output, base)
        result = {"state":"done", "staged":True, "artifacts":{"pptx":output},
                  "hashes":verified["hashes"], "message":"已完成检查",
                  "milestones":{"exported":101}}
        self.s.delivery.prepared_result(self.s.JOBS, jid, result)
        return result

    def mutate_artifact(self, path, part, transform):
        dest = self.s.ROOT / path
        with zipfile.ZipFile(dest) as before:
            parts = {name:before.read(name) for name in before.namelist()}
        parts[part] = transform(parts[part])
        with zipfile.ZipFile(dest, "w") as after:
            for name, body in parts.items():
                after.writestr(name, body)

    def register_kind(self, kind_dir, tid, kind_name):
        folder = self.s.TEMPLATES / "local" / kind_dir / tid
        (folder / "templates").mkdir(parents=True, exist_ok=True)
        (folder / "templates/design_spec.md").write_text(f"---\nkind: {kind_name}\nid: {tid}\n---\n")
        if kind_dir != "brands":
            (folder / "templates/01_content.svg").write_text(
                "<svg xmlns='http://www.w3.org/2000/svg' width='1280' height='720'/>")
        idx_file = folder.parent / f"{kind_dir}_index.json"
        entries = json.loads(idx_file.read_text()) if idx_file.exists() else {}
        entries[tid] = {"summary": f"测试 {kind_name}", "canvas_format": "ppt169", "page_count": 1}
        idx_file.write_text(json.dumps(entries))
        return os.path.relpath(folder, self.s.PM_ROOT)
