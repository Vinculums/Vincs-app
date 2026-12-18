
import gc
import os
import shutil
import sys
import tempfile

os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS", "1")

OUT = os.environ.get("VINC_EMBED_MODEL_PATH", "/srv/vinc/models/e5-int8-rr.onnx")
TOK = os.path.join(os.path.dirname(OUT), "tokenizer.json")
MODEL = os.environ.get("VINC_EMBED_MODEL", "intfloat/multilingual-e5-base")
DIM = int(os.environ.get("VINC_EMBED_DIM", "768"))


def verify_embedding_width(model_path: str, tokenizer_path: str, expected: int) -> int:
    import numpy as np
    import onnxruntime as ort
    from tokenizers import Tokenizer

    enc = Tokenizer.from_file(tokenizer_path).encode("dimension probe")
    ids = np.array([enc.ids], dtype=np.int64)
    supply = {"input_ids": ids,
              "attention_mask": np.array([enc.attention_mask], dtype=np.int64),
              "token_type_ids": np.zeros_like(ids)}
    sess = ort.InferenceSession(model_path, providers=["CPUExecutionProvider"])
    feed = {}
    for spec in sess.get_inputs():
        if spec.name not in supply:
            sys.exit(f"FATAL: 구운 모델이 모르는 입력을 요구한다: {spec.name!r}")
        feed[spec.name] = supply[spec.name]
    got = int(sess.run(None, feed)[0].shape[-1])
    if got != expected:
        sys.exit(
            f"FATAL: 구운 모델의 출력 폭이 {got} 인데 VINC_EMBED_DIM 은 {expected} 다. "
            f"모델({MODEL})과 선언 폭이 어긋났다 — Dockerfile.hub 의 "
            f"VINC_EMBED_MODEL·VINC_EMBED_DIM 를 함께 볼 것"
        )
    return got


_PROBES = ["dimension probe", "검색은 질문의 언어로 문서를 찾는다.", "The keyword arm reads the bigram index.",
           "한국어 질문을 영어 문서에서 찾을 때 무엇이 달라지나요?"]


def export_fp32(model_id: str, out_dir: str) -> str:
    import json

    import huggingface_hub as hf
    import numpy as np
    import onnxruntime as ort
    import torch
    from tokenizers import Tokenizer
    from transformers import AutoModel

    with open(hf.hf_hub_download(model_id, "1_Pooling/config.json"), encoding="utf-8") as fh:
        pooling = json.load(fh)
    if pooling.get("pooling_mode_cls_token") is not True:
        sys.exit(f"FATAL: {model_id} 는 CLS 풀링이 아니다({pooling}) — 런타임이 다른 벡터를 읽는다")

    tok = Tokenizer.from_file(hf.hf_hub_download(model_id, "tokenizer.json"))
    tok.enable_truncation(512)
    tok.enable_padding(pad_id=tok.token_to_id("<pad>"), pad_token="<pad>")
    enc = tok.encode_batch(_PROBES)
    ids = np.array([e.ids for e in enc], dtype=np.int64)
    mask = np.array([e.attention_mask for e in enc], dtype=np.int64)

    def cls(hidden):
        v = hidden[:, 0]
        return v / np.linalg.norm(v, axis=1, keepdims=True)

    class Hidden(torch.nn.Module):
        def __init__(self, m):
            super().__init__()
            self.m = m

        def forward(self, input_ids, attention_mask):
            return self.m(input_ids=input_ids, attention_mask=attention_mask).last_hidden_state

    path = os.path.join(out_dir, "model.onnx")
    m = AutoModel.from_pretrained(model_id, dtype=torch.float32, attn_implementation="eager").eval()
    args = (torch.from_numpy(ids), torch.from_numpy(mask))
    with torch.no_grad():
        ref = cls(Hidden(m)(*args).numpy())
        torch.onnx.export(Hidden(m), args, path,
                          input_names=["input_ids", "attention_mask"], output_names=["last_hidden_state"],
                          dynamic_axes={"input_ids": {0: "b", 1: "t"}, "attention_mask": {0: "b", 1: "t"},
                                        "last_hidden_state": {0: "b", 1: "t"}},
                          opset_version=17, dynamo=False)
    del m
    gc.collect()

    sess = ort.InferenceSession(path, providers=["CPUExecutionProvider"])
    cos = float((cls(sess.run(None, {"input_ids": ids, "attention_mask": mask})[0]) * ref).sum(1).min())
    del sess
    print(f"export: {model_id}@{hf.model_info(model_id).sha} fp32 ONNX 대 torch 최소 코사인 {cos:.6f}",
          flush=True)
    if cos < 0.9999:
        sys.exit("FATAL: 내보낸 fp32 ONNX 가 torch 와 어긋난다")
    return path


os.makedirs(os.path.dirname(OUT), exist_ok=True)

if os.path.exists(OUT) and os.path.exists(TOK):
    print(f"skip-bake: 이미 있는 아티팩트를 검증만 한다 ({OUT})", flush=True)
else:
    import huggingface_hub as hf   # noqa: E402
    import onnxruntime.quantization as ortq   # noqa: E402

    repo_files = hf.list_repo_files(MODEL)
    export_dir = None
    if "onnx/model.onnx" in repo_files:
        fp32 = hf.hf_hub_download(MODEL, "onnx/model.onnx")
        src_bytes = os.path.getsize(fp32)
        for _f in repo_files:
            if (_f.startswith("onnx/") and _f != "onnx/model.onnx"
                    and not _f.endswith((".onnx", ".json", ".model"))):
                src_bytes += os.path.getsize(hf.hf_hub_download(MODEL, _f))
    else:
        export_dir = tempfile.mkdtemp(prefix="vinc-export-")
        fp32 = export_fp32(MODEL, export_dir)
        src_bytes = sum(os.path.getsize(os.path.join(export_dir, f)) for f in os.listdir(export_dir))
    ortq.quantize_dynamic(
        fp32,
        OUT,
        weight_type=ortq.QuantType.QInt8,
        per_channel=True,
        reduce_range=True,
        extra_options={"MatMulConstBOnly": True},
    )
    if export_dir:
        shutil.rmtree(export_dir, ignore_errors=True)

    shutil.copy(hf.hf_hub_download(MODEL, "tokenizer.json"), TOK)

    floor = int(src_bytes * 0.15)
    got = os.path.getsize(OUT)
    if got < floor:
        sys.exit(f"FATAL: 구워진 모델이 너무 작다({got}B < {floor}B, 원본 {src_bytes}B) "
                 f"— 양자화가 제대로 안 됐다")

size = os.path.getsize(OUT)
if not os.path.getsize(TOK):
    sys.exit("FATAL: 토크나이저가 비어 있다")

width = verify_embedding_width(OUT, TOK, DIM)
print(f"baked: model={size}B tokenizer={os.path.getsize(TOK)}B width={width}", flush=True)
