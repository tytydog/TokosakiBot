from pathlib import Path
import json
import hashlib
import urllib.request
import shutil


def download():
    folder = Path(__file__).parent / "private" / "bge"
    folder.mkdir(parents=True, exist_ok=True)
    repo = "Xenova/bge-small-zh-v1.5"
    with urllib.request.urlopen(
        f"https://huggingface.co/api/models/{repo}?blobs=true", timeout=20
    ) as response:
        info = json.load(response)
    for name in ("tokenizer.json", "onnx/model_quantized.onnx"):
        target = folder / Path(name).name
        tmp = target.with_suffix(".part")
        item = next(i for i in info["siblings"] if i["rfilename"] == name)
        with (
            urllib.request.urlopen(
                f"https://huggingface.co/{repo}/resolve/{info['sha']}/{name}?download=true",
                timeout=90,
            ) as response,
            tmp.open("wb") as out,
        ):
            shutil.copyfileobj(response, out)
        if tmp.stat().st_size != item["size"] or (
            "lfs" in item
            and hashlib.sha256(tmp.read_bytes()).hexdigest() != item["lfs"]["sha256"]
        ):
            raise ValueError("下载校验失败")
        tmp.replace(target)
        print(target.name, target.stat().st_size)


if __name__ == "__main__":
    download()
