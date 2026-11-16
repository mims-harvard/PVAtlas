"""The local semantic leg: query encoding with a downloadable model.

Document vectors can be packaged and shipped; query vectors cannot be produced
without the same model that produced them, and a hosted encoder needs a network
call. Running fully offline therefore needs a document index embedded with a
local model and the same local model encoding the query. The two must come from
one model -- mixing encoders does not work.

Two backends, both local weights, both runnable under HF_HUB_OFFLINE=1:

  bge      BAAI/bge-m3, 1024 dimensions, 8192 context, general multilingual,
           CLS pooling
  medcpt   ncbi/MedCPT, 768 dimensions, 512 context, a biomedical ASYMMETRIC
           dual encoder: the query encoder for queries and the article encoder
           for documents. Using one encoder on both sides degrades it.

One measured caveat about medcpt, worth keeping in view: its cross encoder
drops recall@1 on the table sections of this corpus from 0.653 to 0.291. Its
training distribution is PubMed titles and abstracts, and a table rendered as
pipe-separated rows looks nothing like an abstract. The same mismatch very
likely reaches its dual encoder, so "biomedical-specific" is not a reason to
assume it is stronger here. Measure it.
"""
import json, os, threading

_CACHE = {}
_LOCK = threading.Lock()

SPECS = {
    "bge":    {"q": "BAAI/bge-m3", "d": "BAAI/bge-m3", "dim": 1024,
               "maxlen": 1024, "pool": "cls",
               "vec": "bge_m3_emb.npy", "ids": "bge_m3_ids.json"},
    # This should pair the query encoder with the article encoder, since the
    # model is asymmetric. Where the article encoder cannot be fetched, the
    # query encoder is used on both sides. That is not how the model is meant
    # to be used; it is a compromise, and how much it costs has to be measured
    # rather than assumed away.
    "medcpt": {"q": "ncbi/MedCPT-Query-Encoder", "d": "ncbi/MedCPT-Query-Encoder",
               "dim": 768, "maxlen": 512, "pool": "cls",
               "vec": "medcpt_emb.npy", "ids": "medcpt_ids.json"},
}


def _load(backend):
    if backend in _CACHE:
        return _CACHE[backend]
    with _LOCK:
        if backend in _CACHE:
            return _CACHE[backend]
        import numpy as np, torch
        from transformers import AutoTokenizer, AutoModel
        sp = SPECS[backend]
        d = os.environ.get("SFTGEN_EMB_DIR",
                           os.path.join(os.path.dirname(os.path.dirname(
                               os.path.abspath(__file__))), "data"))
        M = np.load(os.path.join(d, sp["vec"]), mmap_mode="r")
        ids = json.load(open(os.path.join(d, sp["ids"])))
        assert M.shape[0] == len(ids), f"{backend}: matrix has {M.shape[0]} rows but there are {len(ids)} ids"
        tok = AutoTokenizer.from_pretrained(sp["q"])
        mdl = AutoModel.from_pretrained(sp["q"])
        dev = "cuda" if torch.cuda.is_available() else "cpu"
        mdl.to(dev).eval()
        _CACHE[backend] = (M, ids, tok, mdl, dev, sp)
        return _CACHE[backend]


def semantic(query, k=8, backend=None):
    """Return [(section_id, score)], the same shape as the hosted semantic leg."""
    import numpy as np, torch
    backend = backend or os.environ.get("PVATLAS_EMB_BACKEND", "bge")
    M, ids, tok, mdl, dev, sp = _load(backend)
    with torch.no_grad():
        enc = tok([query], truncation=True, max_length=sp["maxlen"],
                  return_tensors="pt").to(dev)
        h = mdl(**enc).last_hidden_state[:, 0]
        h = torch.nn.functional.normalize(h.float(), dim=-1)
    q = h.cpu().numpy()[0].astype("float32")
    sc = np.asarray(M @ q)
    top = np.argpartition(-sc, min(k, len(sc) - 1))[:k]
    top = top[np.argsort(-sc[top])]
    return [(ids[int(i)], float(sc[int(i)])) for i in top]
