# Payload for `submit_run.sh --gpu --script scripts/_gpu_check.sh`: checks that the GPU stack of
# the cluster venv works (torch sees the card, a sentence-transformers model loads and encodes).
nvidia-smi --query-gpu=name,memory.total,driver_version --format=csv,noheader
python3 - <<'PY'
import time, torch
print("torch", torch.__version__, "cuda build", torch.version.cuda, "available", torch.cuda.is_available())
assert torch.cuda.is_available(), "no CUDA device visible to torch"
print("device", torch.cuda.get_device_name(0))
from sentence_transformers import SentenceTransformer
model = SentenceTransformer("sentence-transformers/all-MiniLM-L6-v2", device="cuda")
texts = ["A proof-of-stake validator signs blocks.", "An e-money token references one official currency.",
         "The patent describes a permissioned ledger for trade finance."] * 2000
t0 = time.time()
emb = model.encode(texts, batch_size=256, convert_to_tensor=True, normalize_embeddings=True)
print(f"encoded {len(texts)} texts -> {tuple(emb.shape)} in {time.time() - t0:.1f}s")
print("cosine(0,1) = %.3f  cosine(0,2) = %.3f" % (float(emb[0] @ emb[1]), float(emb[0] @ emb[2])))
PY
echo "gpu check finished"
