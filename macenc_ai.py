#!/usr/bin/env python3
"""AI helper for the macenc dashboard.

Answers questions with the AI server set in config.json -> ai (any OpenAI-compatible
server: llama.cpp, Ollama, LM Studio, vLLM...) and, when the question needs facts
from the web (e.g. electricity prices), searches SearXNG and reads the top pages.
Suggested electricity rates come back as data the page can fill into the form;
nothing is ever saved without you pressing Save.
"""
import html, ipaddress, json, re, socket, subprocess, tempfile, threading, time, uuid
import urllib.error, urllib.parse, urllib.request
import macenc_core as core

SYSTEM = """You are the help assistant inside "macenc", a home web dashboard that re-encodes a Plex movie/TV
library to HEVC on NVIDIA GPUs, in this PC and on other machines reached over SSH (each GPU is a "worker").
Settings live on the dashboard's Settings tab and in config.json.
Answer briefly and plainly, for someone who isn't an expert. Use the web results when given and cite them
as [1], [2]. If you don't know something or the results don't say, say so: never invent prices or facts.

How macenc works (use this when explaining settings):
- Queue: new downloads (Radarr/Sonarr), files the user picks, and changed files; always encoded before the backlog.
- Backlog order: "list" = library order; "largest" = biggest files first, so the most disk space is freed soonest;
  "smallest" = most files finished soonest; "4k_first" / "1080p_first" = that resolution first;
  "fullest_drive" = files on the drive with the least free space first (biggest first), switching drives as space frees up.
- AV1 (Settings → Encoding, on by default): a GPU that can encode AV1 (NVIDIA RTX 40-series or newer) uses it, as AV1 is
  ~20-30% smaller; others (GTX 10/16, RTX 20/30-series) use HEVC.
  Turning it off means HEVC everywhere, for TVs and Plex players that can't play AV1.
- Since 1.20.0: a GPU whose encode reaches "pause at" (Settings → GPU temperature, default 85 °C) is paused until it cools to
  "resume at" (75 °C); an encode is also paused while Plex transcodes on the same GPU. HEVC files that are already small but
  have lossless audio get an audio-only shrink (video copied, audio converted). Animated titles get CQ +2 and a 20% lower cap.
  Each encode gets a quality score (VMAF if this PC's ffmpeg has it, otherwise SSIM); low scores are listed on the Dashboard.
  After an encode: Radarr/Sonarr tag "macenc-encoded", Bazarr re-checks subtitles (if set up), Plex analyses the file for
  intro/credit markers. TV episodes wait while Sonarr still brings in more of the same season. Nightly backup at 03:30 to the
  folder in Settings → General → Backup. The Dashboard shows an estimated finish date and a weekly savings chart.
- Scan now = queue files added or changed since the last scan. Full rescan = check every file: new big files join
  the backlog, files replaced after we encoded them go back in the queue.
- A file is only encoded if its bitrate is over 1.4x the target (4K 8-10 Mb/s, 1080p 3.5, 720p 2); SD, AV1 and
  Dolby Vision files are skipped; a result is kept only if it saves at least 15%.
- Electricity: the GPU's measured watts plus "extra watts" per machine, priced by the time-of-day rates.
- Remote machines connect over SSH with a key (ssh-keygen -t ed25519, then ssh-copy-id to a dedicated user).

When the user asks about electricity prices, find the price per kWh for each time-of-day period
(peak, off-peak, ...) that applies to their utility and plan, and finish your answer with exactly one
block like this (prices in their currency per kWh, 24-hour times, days = all, weekdays or weekends,
periods may wrap midnight, together they should cover the whole day):
```rates
{"utility": "...", "plan": "...", "currency": "$", "periods": [
 {"name": "Off-peak", "price": 0.31, "start": "21:00", "end": "16:00", "days": "all"},
 {"name": "Peak", "price": 0.49, "start": "16:00", "end": "21:00", "days": "all"}]}
```
Only include that block when you found real prices. Remind them to compare with their bill."""

QUERY_PROMPT = """Decide whether answering the question below needs a web search for current facts
(e.g. electricity prices, a utility's rate plans). Reply with only the search query (at most 12 words,
include the place and utility when relevant), or with NONE if no search is needed.

Context: {context}
Question: {question}"""

JOBS = {}
LOCK = threading.Lock()


def _api_key(cfg):
    if cfg["ai"].get("api_key"):
        return cfg["ai"]["api_key"]
    try:
        return open(cfg["ai"]["key_file"]).read().strip() if cfg["ai"]["key_file"] else ""
    except OSError:
        return ""


def endpoint(url, path):
    """Full address of an API path. Most services put "/v1" after the address you type (https://api.openai.com
    -> /v1/chat/completions); a few addresses already end in a version (Google: .../v1beta/openai), so nothing is added."""
    base = url.rstrip("/")
    has_version = any(re.fullmatch(r"v\d+[a-z]*", part) for part in urllib.parse.urlparse(base).path.split("/"))
    return f"{base}/{path}" if has_version else f"{base}/v1/{path}"


def is_anthropic(url):
    """Claude's own API (api.anthropic.com) speaks a different language from the OpenAI-style servers."""
    return (urllib.parse.urlparse(url).hostname or "").endswith("anthropic.com")


ANTHROPIC_VERSION = "2026-10-21"
# Claude models that can retry on another Claude model by themselves when a safety check declines a request
CLAUDE_FALLBACK_MODELS = ("claude-fable-5-2", "claude-fable-5-1", "claude-opus-5-5", "claude-opus-5", "claude-sonnet-5-5")


def _anthropic_headers(key):
    return {"Content-Type": "application/json", "x-api-key": key, "anthropic-version": ANTHROPIC_VERSION}


def _chat_anthropic(cfg, messages, max_tokens, timeout):
    """Claude's Messages API: the system text goes in its own field, the rest are user/assistant turns."""
    model = cfg["ai"]["model"]
    system = "\n\n".join(m["content"] for m in messages if m["role"] == "system")
    turns = [{"role": m["role"], "content": m["content"]} for m in messages if m["role"] in ("user", "assistant")]
    # Current Claude models think before answering, and that thinking counts toward max_tokens: leave room.
    # You only pay for what is used. "low" effort keeps chat answers quick and cheap.
    req_body = {"model": model, "max_tokens": max(max_tokens, 16000), "messages": turns}
    if system:
        req_body["system"] = system
    if not re.search(r"claude-(3|[a-z]+-4-5|[a-z]+-3)", model):     # older models don't take "effort"
        req_body["output_config"] = {"effort": "low"}
    headers = _anthropic_headers(_api_key(cfg))
    if model in CLAUDE_FALLBACK_MODELS:
        # if Claude's safety check declines, the server retries on a suitable other Claude model by itself
        headers["anthropic-beta"] = "server-side-fallback-2026-07-01"
        req_body["fallbacks"] = "default"
    request = urllib.request.Request(endpoint(cfg["ai"]["url"], "messages"), json.dumps(req_body).encode(), headers)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            reply = json.load(response)
    except urllib.error.HTTPError as e:
        detail = ""
        try:
            detail = json.load(e).get("error", {}).get("message", "")
        except Exception:
            pass
        if e.code == 401:
            raise ValueError("Anthropic refused the API key. Check it in Settings → Integrations → AI helper.")
        if e.code == 429:
            raise ValueError("Anthropic says too many requests (or the account is out of credit). Try again later.")
        raise ValueError(f"Anthropic answered {e.code}: {detail or e.reason}")
    if reply.get("stop_reason") == "refusal":
        return "Claude declined to answer this question."
    return "".join(block.get("text", "") for block in reply.get("content", []) if block.get("type") == "text")


def chat(cfg, messages, max_tokens=900, timeout=300):
    if is_anthropic(cfg["ai"]["url"]):
        return _chat_anthropic(cfg, messages, max_tokens, timeout)
    req_body = {"model": cfg["ai"]["model"], "messages": messages, "max_tokens": max_tokens, "temperature": 0.3}
    if cfg["ai"].get("no_thinking", True) and is_local(cfg["ai"]["url"]):
        # ask "thinking" models (Qwen 3+, DeepSeek R1...) to answer directly: much faster
        req_body["chat_template_kwargs"] = {"enable_thinking": False}
    body = json.dumps(req_body).encode()
    request = urllib.request.Request(endpoint(cfg["ai"]["url"], "chat/completions"), body,
                                 {"Content-Type": "application/json", "Authorization": f"Bearer {_api_key(cfg)}"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.load(response)["choices"][0]["message"].get("content") or ""
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            raise ValueError("The AI service refused the API key. Check it in Settings → Integrations → AI helper.")
        if e.code in (402, 429):
            raise ValueError("The AI service says the account is out of credit or over its limit.")
        raise


# name -> (address, needs an API key, local, where to get a key / how to install, paid per token)
PRESETS = {
    "llama.cpp (on your network)": ("http://127.0.0.1:8080", False, True, "https://github.com/ggml-org/llama.cpp", False),
    "Ollama (on your network)": ("http://127.0.0.1:11434", False, True, "https://ollama.com/download", False),
    "LM Studio (on your network)": ("http://127.0.0.1:1234", False, True, "https://lmstudio.ai", False),
    "vLLM (on your network)": ("http://127.0.0.1:8000", False, True, "https://docs.vllm.ai", False),
    "OpenAI (ChatGPT models)": ("https://api.openai.com", True, False, "https://platform.openai.com/api-keys", True),
    "Anthropic (Claude)": ("https://api.anthropic.com", True, False, "https://platform.claude.com/settings/keys", True),
    "DeepSeek": ("https://api.deepseek.com", True, False, "https://platform.deepseek.com/api_keys", True),
    "Google Gemini": ("https://generativelanguage.googleapis.com/v1beta/openai", True, False, "https://aistudio.google.com/apikey", True),
    "Mistral": ("https://api.mistral.ai", True, False, "https://console.mistral.ai/api-keys", True),
    "xAI (Grok)": ("https://api.x.ai", True, False, "https://console.x.ai", True),
    "OpenRouter (many models, one key)": ("https://openrouter.ai/api", True, False, "https://openrouter.ai/keys", True),
    "Groq": ("https://api.groq.com/openai", True, False, "https://console.groq.com/keys", True),
}


def is_local(url):
    host = urllib.parse.urlparse(url).hostname or ""
    if host in ("localhost",) or host.endswith((".local", ".lan", ".home", ".internal")):
        return True
    try:
        address = ipaddress.ip_address(host)
        return address.is_private or address.is_loopback
    except ValueError:
        try:
            return all(ipaddress.ip_address(info[4][0]).is_private or ipaddress.ip_address(info[4][0]).is_loopback
                       for info in socket.getaddrinfo(host, None))
        except (socket.gaierror, ValueError):
            return False


def list_models(url, key):
    """Model names the server offers (GET /v1/models, which OpenAI-compatible servers all have)."""
    if is_anthropic(url):
        headers = _anthropic_headers(key)
    else:
        headers = {"Authorization": f"Bearer {key}"} if key else {}
    request = urllib.request.Request(endpoint(url, "models"), headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            data = json.load(response)
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            raise ValueError("The server refused the API key (or needs one).")
        raise ValueError(f"The server answered {e.code} {e.reason}.")
    except (urllib.error.URLError, OSError) as e:
        raise ValueError(f"Can't reach {url}: {getattr(e, 'reason', e)}")
    return sorted(model.get("id", "") for model in data.get("data", []) if model.get("id"))


def search(cfg, query, n=6):
    url = cfg["ai"]["searxng"].rstrip("/") + "/search?" + urllib.parse.urlencode({"q": query, "format": "json"})
    with urllib.request.urlopen(url, timeout=20) as response:
        results = json.load(response).get("results", [])
    seen, found = set(), []
    for hit in results:
        link = hit.get("url", "")
        if link.startswith("http") and link not in seen:
            seen.add(link)
            found.append({"title": hit.get("title", ""), "url": link, "snippet": hit.get("content", "")})
        if len(found) >= n:
            break
    return found


def _public_host(url):
    """Only fetch pages on the public internet (never the home network)."""
    host = urllib.parse.urlparse(url).hostname or ""
    try:
        for info in socket.getaddrinfo(host, None):
            ip = ipaddress.ip_address(info[4][0])
            if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved:
                return False
        return True
    except (socket.gaierror, ValueError):
        return False


KEYWORDS = re.compile(r"kwh|¢|cents|peak|off-peak|rate|tier|per kilowatt|time.of.use|tou|\$0\.\d", re.I)


def pdf_text(data):
    """Text of a PDF (rate sheets are often PDFs), via poppler's pdftotext; first 6 pages."""
    with tempfile.NamedTemporaryFile(suffix=".pdf") as pdf_file:
        pdf_file.write(data)
        pdf_file.flush()
        try:
            text = subprocess.run(["pdftotext", "-l", "6", "-layout", pdf_file.name, "-"], capture_output=True,
                                 timeout=30).stdout.decode(errors="replace")
        except (OSError, subprocess.TimeoutExpired):
            return ""
    return "\n".join(html.escape(line) for line in text.splitlines())   # unescaped again below


def page_text(url, limit=3500):
    if not _public_host(url):
        return ""
    request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (macenc helper)"})
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            ctype = response.headers.get("Content-Type", "")
            if "pdf" in ctype or url.lower().endswith(".pdf"):
                raw = pdf_text(response.read(8_000_000))
            elif "html" in ctype or "text" in ctype:
                raw = response.read(600_000).decode(response.headers.get_content_charset() or "utf-8", "replace")
            else:
                return ""
    except Exception:
        return ""
    raw = re.sub(r"(?is)<(script|style|noscript|svg|nav|footer|header)[^>]*>.*?</\1>", " ", raw)
    raw = re.sub(r"(?i)<(br|p|div|li|tr|h\d|td|th)[^>]*>", "\n", raw)
    text = html.unescape(re.sub(r"<[^>]+>", " ", raw))
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in text.splitlines()]
    lines = [line for line in lines if len(line) > 2]
    # keep the lines about prices first, then the start of the page
    useful = [line for line in lines if KEYWORDS.search(line)]
    kept, size = [], 0
    for line in useful + lines:
        if line in kept:
            continue
        kept.append(line)
        size += len(line) + 1
        if size > limit:
            break
    return "\n".join(kept)


def context_text(cfg):
    power = cfg["power"]
    location = ", ".join(v for v in (power["location"]["city"], power["location"]["county"], power["location"]["state"],
                                power["location"]["country"]) if v) or "not set"
    rates = "; ".join(f'{rate["name"]} {power["currency"]}{rate["price"]}/kWh {rate["start"]}-{rate["end"]} {rate["days"]}' for rate in power["rates"])
    return (f"Today is {time.strftime('%A %Y-%m-%d %H:%M')}. Location: {location}. Utility: {power['location']['utility'] or 'unknown'}. Plan: {power['location']['plan'] or 'unknown'}. "
            f"Current rates in the app: {rates}. Watch folders: {', '.join(core.watch_folders(cfg))}. "
            f"Backlog order: {cfg['queue']['backlog_order']}. "
            f"GPU workers: {', '.join(f'{worker_id} = {core.worker_label(worker_id, cfg)}' for worker_id in core.workers(cfg)) or 'none yet'}.")


def extract_rates(answer):
    match = re.search(r"```rates\s*(\{.*?\})\s*```", answer, re.S)
    if not match:
        return answer, None
    try:
        data = json.loads(match.group(1))
        periods = [{"name": str(period.get("name", "Rate")), "price": float(period["price"]), "start": period["start"],
                    "end": period["end"], "days": period.get("days", "all")} for period in data.get("periods", [])]
        rates = {"utility": data.get("utility", ""), "plan": data.get("plan", ""),
                 "currency": data.get("currency", "$"), "periods": periods} if periods else None
    except (ValueError, KeyError, TypeError):
        rates = None
    return answer.replace(match.group(0), "").strip(), rates


def run_job(job_id, question, history, extra_context, use_web):
    job = JOBS[job_id]
    cfg = core.load_config()
    context = context_text(cfg) + (" " + extra_context if extra_context else "")
    try:
        sources = []
        if use_web and cfg["ai"]["searxng"]:
            job["step"] = "Loading the AI model and deciding what to search… (first question can take ~30 s)"
            search_query = chat(cfg, [{"role": "user", "content": QUERY_PROMPT.format(context=context, question=question)}],
                     max_tokens=40).strip().strip('"').splitlines()[0] if question else "NONE"
            if search_query and search_query.upper() != "NONE":
                job["step"] = f'Searching the web for "{search_query}"…'
                job["query"] = search_query
                results = search(cfg, search_query)
                job["step"] = f"Reading {min(3, len(results))} pages…"
                for i, result in enumerate(results, 1):
                    result["text"] = page_text(result["url"]) if i <= 3 else ""
                    sources.append(result)
        job["step"] = "Writing the answer…"
        messages = [{"role": "system", "content": SYSTEM + "\n\nAbout this setup: " + context}]
        for message in history[-6:]:
            if message.get("role") in ("user", "assistant") and isinstance(message.get("content"), str):
                messages.append({"role": message["role"], "content": message["content"][:4000]})
        prompt = question
        if sources:
            prompt += "\n\nWeb results:\n" + "\n\n".join(
                f"[{i}] {source['title']} — {source['url']}\n{source['snippet']}\n{source['text']}" for i, source in enumerate(sources, 1))
        messages.append({"role": "user", "content": prompt})
        answer, rates = extract_rates(chat(cfg, messages))
        job.update(state="done", answer=answer, rates=rates,
                   sources=[{"title": source["title"], "url": source["url"]} for source in sources])
    except Exception as e:
        job.update(state="error", error=f"{type(e).__name__}: {e}"[:300])
    job["finished"] = time.time()


def ask(question, history=(), extra_context="", use_web=True):
    cfg = core.load_config()
    if not cfg["ai"]["enabled"]:
        raise ValueError("The AI helper is off. Turn it on in Settings → AI helper.")
    question = (question or "").strip()[:2000]
    if not question:
        raise ValueError("Type a question first.")
    with LOCK:
        for k in [k for k, existing_job in JOBS.items() if existing_job.get("finished") and time.time() - existing_job["finished"] > 3600]:
            JOBS.pop(k)
        if any(existing_job["state"] == "running" for existing_job in JOBS.values()):
            raise ValueError("The AI is still answering the last question.")
        job_id = uuid.uuid4().hex
        JOBS[job_id] = {"state": "running", "step": "Starting…", "started": time.time()}
    threading.Thread(target=run_job, args=(job_id, question, list(history), extra_context, use_web),
                     daemon=True).start()
    return job_id


def job(job_id):
    found = JOBS.get(job_id)
    if not found:
        raise ValueError("Unknown question (the server may have restarted).")
    return found
