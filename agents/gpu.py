"""Where GPU work runs: this machine's NVIDIA GPU (Kaggle/Colab), or Modal's cloud GPUs (GitHub Actions)."""
from .common import log


def local_gpu() -> bool:
    try:
        import torch
        return torch.cuda.device_count() > 0
    except ImportError:
        return False


def use_modal(cfg: dict) -> bool:
    """Modal is used only when it is enabled and there is no GPU here (a free local GPU always wins)."""
    return bool(cfg.get("modal", {}).get("enabled")) and not local_gpu()


def gpu_list(cfg: dict) -> str:
    """modal.gpu as "L4,A10,T4": GPU types to accept, in order of preference."""
    g = cfg.get("modal", {}).get("gpu", "L4,A10,T4")
    return ",".join(g) if isinstance(g, list) else g


def on_modal(cfg: dict, function: str, *args):
    """Run one function of cloud/modal_app.py on a Modal GPU and return its result."""
    import os

    import modal

    m = cfg.get("modal", {})
    os.environ["SHORTS_MODAL_GPU"] = gpu_list(cfg)
    os.environ["SHORTS_MODAL_TIMEOUT"] = str(int(m.get("timeout_minutes", 60) * 60))
    from cloud import modal_app

    log("gpu", f"Running {function} on a Modal GPU ({gpu_list(cfg)}, first free one)...")
    with modal.enable_output(), modal_app.app.run():
        return getattr(modal_app, function).remote(*args)


# ---- Monthly spending guard ------------------------------------------------------------------
# Modal's own spend limit (set in its dashboard) is the hard stop. This is the second guard: it keeps
# a record of estimated Modal costs and gives each day only its fair share of what is left this month.
SPEND_FILE = None  # set below; a variable so tests can point it elsewhere
PRICES = {"T4": 0.000150, "L4": 0.000206, "A10": 0.000275, "L40S": 0.000553}  # $/s, modal.com/pricing
OVERHEAD = 1.5  # the 2 CPU cores and 36 GB memory the video container reserves, on top of the GPU price


def _spend_file():
    from .common import ROOT
    return SPEND_FILE or ROOT / "data" / "spend.json"


def _month() -> str:
    import time
    return time.strftime("%Y-%m")


def spent_this_month() -> float:
    import json
    f = _spend_file()
    return json.loads(f.read_text()).get(_month(), 0.0) if f.exists() else 0.0


def record_spend(usd: float):
    import json
    f = _spend_file()
    data = json.loads(f.read_text()) if f.exists() else {}
    data[_month()] = round(data.get(_month(), 0.0) + usd, 4)
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(data, indent=2))


def price_per_second(cfg: dict) -> float:
    """Priced as the most expensive GPU type allowed, so the guard never under-counts."""
    return max(PRICES.get(g.strip(), 0.000553) for g in gpu_list(cfg).split(",")) * OVERHEAD


def todays_gpu_seconds(cfg: dict, wanted_seconds: float) -> float:
    """GPU seconds allowed today: what was asked, capped by today's fair share of this month's limit."""
    import calendar
    import time

    m = cfg.get("modal", {})
    limit = m.get("monthly_usd_limit", 34.0)  # $30 free credits + the $4 Modal spend limit
    remaining = limit - spent_this_month()
    now = time.localtime()
    days_left = calendar.monthrange(now.tm_year, now.tm_mon)[1] - now.tm_mday + 1
    allowed = max(0.0, remaining / days_left / price_per_second(cfg))
    if allowed < wanted_seconds:
        log("gpu", f"Monthly limit: ${remaining:.2f} left for {days_left} days, so {allowed / 60:.0f} GPU minutes today.")
    return min(wanted_seconds, allowed)


def on_modal_metered(cfg: dict, function: str, *args):
    """on_modal, recording the estimated cost of the wall-clock time it took."""
    import time
    started = time.time()
    try:
        return on_modal(cfg, function, *args)
    finally:
        cost = (time.time() - started) * price_per_second(cfg)
        record_spend(cost)
        log("gpu", f"Modal {function}: ~${cost:.2f}; this month ~${spent_this_month():.2f}.")
