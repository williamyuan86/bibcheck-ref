"""BibCheck 独立 Web 应用。"""

from __future__ import annotations

import json
import os
import tempfile
import threading
import uuid
from pathlib import Path
from queue import Queue

from flask import Flask, Response, jsonify, render_template, request, send_file, stream_with_context

from bibcheck.config import BibCheckConfig
from bibcheck.models import VerificationReport
from bibcheck.report.html import generate_html
from bibcheck.report.markdown import generate_markdown
from bibcheck.verifier import BibVerifier


# 任务存储
_jobs: dict = {}  # job_id -> {"status", "report", "progress_queue", "error"}


def create_app(config: BibCheckConfig | None = None) -> Flask:
    app = Flask(__name__, template_folder="templates")
    app.config["MAX_CONTENT_LENGTH"] = 16 * 1024 * 1024  # 16MB
    _config = config or BibCheckConfig.load()

    @app.route("/")
    def index():
        return render_template("index.html")

    @app.route("/api/verify", methods=["POST"])
    def verify():
        if "file" not in request.files:
            return jsonify({"error": "No file uploaded"}), 400

        file = request.files["file"]
        if not file.filename:
            return jsonify({"error": "Empty filename"}), 400

        ext = Path(file.filename).suffix.lower()
        if ext not in (".bib", ".pdf"):
            return jsonify({"error": f"Unsupported file type: {ext}"}), 400

        # 保存上传文件到临时目录
        tmp_dir = tempfile.mkdtemp()
        tmp_path = os.path.join(tmp_dir, file.filename)
        file.save(tmp_path)

        # 创建任务
        job_id = str(uuid.uuid4())[:8]
        progress_queue: Queue = Queue()
        _jobs[job_id] = {
            "status": "running",
            "report": None,
            "progress_queue": progress_queue,
            "error": None,
        }

        def run_verification():
            try:
                verifier = BibVerifier(_config)

                def on_progress(current, total, cite_key):
                    progress_queue.put({
                        "current": current,
                        "total": total,
                        "cite_key": cite_key,
                    })

                report = verifier.verify_file(tmp_path, progress_callback=on_progress)
                verifier.close()
                _jobs[job_id]["report"] = report
                _jobs[job_id]["status"] = "completed"
            except Exception as e:
                _jobs[job_id]["error"] = str(e)
                _jobs[job_id]["status"] = "failed"
            finally:
                progress_queue.put(None)  # sentinel
                # 清理临时文件
                try:
                    os.unlink(tmp_path)
                    os.rmdir(tmp_dir)
                except OSError:
                    pass

        thread = threading.Thread(target=run_verification, daemon=True)
        thread.start()

        return jsonify({"job_id": job_id})

    @app.route("/api/status/<job_id>")
    def status_sse(job_id):
        if job_id not in _jobs:
            return jsonify({"error": "Job not found"}), 404

        def generate():
            queue = _jobs[job_id]["progress_queue"]
            while True:
                msg = queue.get()
                if msg is None:
                    # 任务结束
                    job = _jobs[job_id]
                    if job["status"] == "completed":
                        report = job["report"]
                        yield f"data: {json.dumps({'status': 'completed', 'summary': report.summary}, ensure_ascii=False)}\n\n"
                    else:
                        yield f"data: {json.dumps({'status': 'failed', 'error': job.get('error', 'Unknown error')}, ensure_ascii=False)}\n\n"
                    break
                else:
                    yield f"data: {json.dumps({'status': 'running', **msg}, ensure_ascii=False)}\n\n"

        return Response(
            stream_with_context(generate()),
            mimetype="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @app.route("/api/report/<job_id>")
    def get_report(job_id):
        if job_id not in _jobs:
            return jsonify({"error": "Job not found"}), 404

        job = _jobs[job_id]
        if job["status"] != "completed" or job["report"] is None:
            return jsonify({"error": "Report not ready"}), 202

        fmt = request.args.get("format", "json")
        report = job["report"]

        if fmt == "json":
            return jsonify(report.summary)
        elif fmt == "html":
            html = generate_html(report)
            return Response(html, mimetype="text/html")
        elif fmt == "md":
            md = generate_markdown(report)
            return Response(md, mimetype="text/plain; charset=utf-8")
        else:
            return jsonify({"error": f"Unknown format: {fmt}"}), 400

    return app


if __name__ == "__main__":
    app = create_app()
    app.run(host="0.0.0.0", port=8765, debug=True)
