import io
import os
import shutil
import subprocess
import tempfile
import uuid

from flask import Flask, request, send_file, jsonify, render_template

import pikepdf
from PIL import Image

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 200 * 1024 * 1024  # 200 MB upload cap

GHOSTSCRIPT_BIN = shutil.which("gs") or shutil.which("gswin64c")

# Quality presets. Ghostscript has its own named presets; the pikepdf/Pillow
# fallback maps the same names to a target DPI + JPEG quality.
GS_PRESETS = {
    "screen": "/screen",     # smallest, ~72dpi images
    "ebook": "/ebook",       # good balance, ~150dpi
    "printer": "/printer",   # higher quality, ~300dpi
}

FALLBACK_PRESETS = {
    "screen": {"dpi": 72, "jpeg_quality": 45},
    "ebook": {"dpi": 120, "jpeg_quality": 60},
    "printer": {"dpi": 200, "jpeg_quality": 75},
}


def compress_with_ghostscript(input_path, output_path, level):
    preset = GS_PRESETS.get(level, "/ebook")
    cmd = [
        GHOSTSCRIPT_BIN,
        "-sDEVICE=pdfwrite",
        "-dCompatibilityLevel=1.4",
        f"-dPDFSETTINGS={preset}",
        "-dNOPAUSE",
        "-dQUIET",
        "-dBATCH",
        f"-sOutputFile={output_path}",
        input_path,
    ]
    result = subprocess.run(cmd, capture_output=True, timeout=180)
    if result.returncode != 0 or not os.path.exists(output_path):
        raise RuntimeError(result.stderr.decode(errors="ignore") or "Ghostscript failed")


def compress_with_pikepdf(input_path, output_path, level):
    """Fallback path: walk every image XObject in the PDF, downsample it to
    the target DPI-equivalent scale and re-encode as JPEG at the target
    quality, then save the PDF with stream compression on."""
    settings = FALLBACK_PRESETS.get(level, FALLBACK_PRESETS["ebook"])
    jpeg_quality = settings["jpeg_quality"]
    # Assume a typical embedded-image DPI of ~300 as the baseline to scale down from.
    scale_factor = min(1.0, settings["dpi"] / 300)

    pdf = pikepdf.open(input_path)

    for page in pdf.pages:
        if "/Resources" not in page or "/XObject" not in page["/Resources"]:
            continue
        xobjects = page["/Resources"]["/XObject"]
        for name in list(xobjects.keys()):
            xobj = xobjects[name]
            if xobj.get("/Subtype") != "/Image":
                continue
            try:
                pdf_image = pikepdf.PdfImage(xobj)
                pil_image = pdf_image.as_pil_image()
            except Exception:
                continue  # unsupported colorspace/filter, leave image untouched

            if pil_image.mode in ("CMYK", "P"):
                pil_image = pil_image.convert("RGB")

            new_w = max(1, int(pil_image.width * scale_factor))
            new_h = max(1, int(pil_image.height * scale_factor))
            if new_w < pil_image.width:
                pil_image = pil_image.resize((new_w, new_h), Image.LANCZOS)

            buf = io.BytesIO()
            save_kwargs = {"quality": jpeg_quality, "optimize": True}
            if pil_image.mode == "RGBA":
                pil_image = pil_image.convert("RGB")
            pil_image.save(buf, format="JPEG", **save_kwargs)
            buf.seek(0)

            try:
                pikepdf.PdfImage(xobj).replace(
                    pikepdf.Name("/DCTDecode"), buf.getvalue(),
                    pil_image.width, pil_image.height,
                )
            except Exception:
                # Older pikepdf versions don't have .replace(); rebuild manually.
                new_image = pikepdf.Stream(pdf, buf.getvalue())
                new_image["/Type"] = pikepdf.Name("/XObject")
                new_image["/Subtype"] = pikepdf.Name("/Image")
                new_image["/Width"] = pil_image.width
                new_image["/Height"] = pil_image.height
                new_image["/ColorSpace"] = pikepdf.Name("/DeviceRGB")
                new_image["/BitsPerComponent"] = 8
                new_image["/Filter"] = pikepdf.Name("/DCTDecode")
                xobjects[name] = new_image

    pdf.save(
        output_path,
        compress_streams=True,
        object_stream_mode=pikepdf.ObjectStreamMode.generate,
        recompress_flate=True,
    )
    pdf.close()


@app.route("/")
def index():
    return render_template("index.html", engine="Ghostscript" if GHOSTSCRIPT_BIN else "pikepdf + Pillow")


@app.route("/compress", methods=["POST"])
def compress():
    if "file" not in request.files:
        return jsonify({"error": "No file uploaded"}), 400

    upload = request.files["file"]
    if upload.filename == "" or not upload.filename.lower().endswith(".pdf"):
        return jsonify({"error": "Please upload a .pdf file"}), 400

    level = request.form.get("level", "ebook")
    if level not in ("screen", "ebook", "printer"):
        level = "ebook"

    workdir = tempfile.mkdtemp(prefix="pdfcompress_")
    input_path = os.path.join(workdir, "input.pdf")
    output_path = os.path.join(workdir, "output.pdf")
    upload.save(input_path)
    original_size = os.path.getsize(input_path)

    try:
        if GHOSTSCRIPT_BIN:
            compress_with_ghostscript(input_path, output_path, level)
        else:
            compress_with_pikepdf(input_path, output_path, level)
    except Exception as e:
        shutil.rmtree(workdir, ignore_errors=True)
        return jsonify({"error": f"Compression failed: {e}"}), 500

    compressed_size = os.path.getsize(output_path)

    # If compression somehow made it bigger (rare, e.g. already-optimized PDF),
    # just return the original.
    if compressed_size >= original_size:
        output_path = input_path
        compressed_size = original_size

    download_name = os.path.splitext(upload.filename)[0] + "-compressed.pdf"

    response = send_file(
        output_path,
        mimetype="application/pdf",
        as_attachment=True,
        download_name=download_name,
    )
    response.headers["X-Original-Size"] = str(original_size)
    response.headers["X-Compressed-Size"] = str(compressed_size)
    response.headers["Access-Control-Expose-Headers"] = "X-Original-Size, X-Compressed-Size"

    @response.call_on_close
    def cleanup():
        shutil.rmtree(workdir, ignore_errors=True)

    return response


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port, debug=False)

    #  python -m venv .venv   