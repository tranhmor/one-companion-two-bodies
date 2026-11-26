"""Install the pinned public model in personal app data, never in the workspace."""
import hashlib
import json
from pathlib import Path
import shutil
import sys
import tarfile
import time
import urllib.request
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from woz.natural import MODEL_NAME, MODEL_URL, MODEL_SHA256, MODEL_BYTES, REQUIRED, model_dir


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def install():
    target = model_dir().resolve()
    parent = target.parent
    parent.mkdir(parents=True, exist_ok=True)
    if (target / "install.json").is_file():
        record = json.loads((target / "install.json").read_text(encoding="utf-8"))
        if (record.get("archive_sha256") == MODEL_SHA256
                and all((target / name).is_file() and digest(target / name) == value
                        for name, value in record.get("files", {}).items())
                and all((target / name).is_file() for name in REQUIRED)):
            print("自然中文模型已就绪：" + str(target), flush=True)
            return
    if target.exists():
        raise RuntimeError("已有模型不完整或校验不符，请先检查个人模型目录；安装器不会覆盖它")
    archive = parent / (MODEL_NAME + ".tar.bz2")
    if not archive.is_file() or archive.stat().st_size != MODEL_BYTES or digest(archive) != MODEL_SHA256:
        partial = archive.with_suffix(".partial")
        total, last = 0, time.monotonic()
        with urllib.request.urlopen(MODEL_URL, timeout=45) as response, partial.open("wb") as output:
            while block := response.read(1024 * 1024):
                total += len(block)
                if total > MODEL_BYTES:
                    raise ValueError("模型下载大小超出固定版本，停止安装")
                output.write(block)
                if time.monotonic() - last > 5:
                    print(f"模型下载：{total // 1024**2} / {MODEL_BYTES // 1024**2} MB", flush=True)
                    last = time.monotonic()
        if total != MODEL_BYTES or digest(partial) != MODEL_SHA256:
            raise ValueError("模型 SHA-256 不符，停止安装")
        partial.replace(archive)
    staging = (parent / ("install-" + uuid.uuid4().hex)).resolve()
    staging.mkdir()
    print("模型下载校验通过，正在解压…", flush=True)
    total = 0
    with tarfile.open(archive, "r|bz2") as bundle:
        for member in bundle:
            parts = Path(member.name).parts
            destination = (staging / member.name).resolve()
            if (not parts or parts[0] != MODEL_NAME or "\\" in member.name
                    or not destination.is_relative_to(staging) or not (member.isfile() or member.isdir())):
                raise ValueError("模型压缩包包含意外路径或文件类型")
            total += member.size
            if total > 1024**3:
                raise ValueError("模型解压大小超出限制")
            if member.isdir():
                destination.mkdir(parents=True, exist_ok=True)
            else:
                destination.parent.mkdir(parents=True, exist_ok=True)
                with bundle.extractfile(member) as source, destination.open("wb") as output:
                    shutil.copyfileobj(source, output)
    unpacked = staging / MODEL_NAME
    if not all((unpacked / name).is_file() for name in REQUIRED):
        raise ValueError("模型缺少必要文件")
    files = {p.relative_to(unpacked).as_posix(): digest(p) for p in unpacked.rglob("*") if p.is_file()}
    (unpacked / "install.json").write_text(json.dumps({"source": MODEL_URL, "archive_sha256": MODEL_SHA256,
        "files": files}, indent=2), encoding="utf-8")
    unpacked.rename(target)
    staging.rmdir()  # Only the now-empty, newly created staging directory.
    print("自然中文模型已就绪：" + str(target), flush=True)


if __name__ == "__main__":
    install()
