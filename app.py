import os, re, json, time, uuid, threading, sqlite3, hashlib, io
from flask import Flask, request, jsonify, send_file, Response, abort
import requests, yt_dlp

app = Flask(__name__)
DB = os.environ.get("SCPLAYER_DB", "library.db")
CACHE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "cache")
os.makedirs(CACHE, exist_ok=True)
_local = threading.local()

def db():
    if not hasattr(_local, "c"):
        _local.c = sqlite3.connect(DB, check_same_thread=False)
        _local.c.row_factory = sqlite3.Row
        _local.c.execute("PRAGMA journal_mode=WAL")
        _local.c.executescript("""
        CREATE TABLE IF NOT EXISTS tracks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            source TEXT, source_id TEXT UNIQUE, title TEXT, artist TEXT,
            genre TEXT, duration REAL, url TEXT, local_path TEXT,
            artwork_url TEXT, added_at TEXT DEFAULT CURRENT_TIMESTAMP
        );
        CREATE INDEX IF NOT EXISTS i_artist ON tracks(artist);
        CREATE INDEX IF NOT EXISTS i_genre ON tracks(genre);
        """)
    return _local.c

db()

def upsert(t):
    c = db()
    c.execute("""INSERT INTO tracks (source,source_id,title,artist,genre,duration,url,local_path,artwork_url)
        VALUES (?,?,?,?,?,?,?,?,?)
        ON CONFLICT(source_id) DO UPDATE SET
        title=excluded.title, artist=COALESCE(excluded.artist,tracks.artist),
        genre=COALESCE(excluded.genre,tracks.genre),
        duration=COALESCE(excluded.duration,tracks.duration),
        url=COALESCE(excluded.url,tracks.url),
        local_path=COALESCE(excluded.local_path,tracks.local_path),
        artwork_url=COALESCE(excluded.artwork_url,tracks.artwork_url)""",
        (t.get("source"), str(t.get("source_id")), t.get("title") or "Untitled",
         t.get("artist"), t.get("genre"), t.get("duration"), t.get("url"),
         t.get("local_path"), t.get("artwork_url")))
    c.commit()
    return c.execute("SELECT id FROM tracks WHERE source_id=?", (str(t.get("source_id")),)).fetchone()["id"]

JOBS = {}

class Job:
    def __init__(self, kind):
        self.id = uuid.uuid4().hex[:10]
        self.kind = kind
        self.status = "running"
        self.done = 0
        self.total = 0
        self.logs = []
    def log(self, m): self.logs.append(f"[{time.strftime('%H:%M:%S')}] {m}"); self.logs = self.logs[-150:]
    def as_dict(self):
        return {"id": self.id, "kind": self.kind, "status": self.status,
                "done": self.done, "total": self.total, "logs": self.logs}

def spawn(job, fn, *a, **kw):
    JOBS[job.id] = job
    def run():
        try:
            fn(*a, job=job, **kw)
            job.status = "done"
        except Exception as e:
            job.status = "error"
            job.log(f"ERROR: {e}")
    threading.Thread(target=run, daemon=True).start()
    return job

def sc_import(url, cookies_text, job):
    m = re.search(r'soundcloud\.com/([^/]+)', url)
    if not m:
        raise RuntimeError("Неверная ссылка. Нужно: https://soundcloud.com/твой_ник/likes")
    user = m.group(1)
    
    job.log(f"Ищу профиль: {user}")
    
    # 1. Форматируем куки для yt-dlp
    opts = {"quiet": True, "no_warnings": True, "skip_download": True,
            "ignoreerrors": True, "extract_flat": "in_playlist"}
            
    if cookies_text:
        cookie_path = "/tmp/sc_cookies.txt"
        with open(cookie_path, "w") as f:
            f.write("# Netscape HTTP Cookie File\n")
            for line in cookies_text.splitlines():
                if not line.strip() or line.startswith("#"): continue
                parts = line.split("\t")
                if len(parts) >= 7:
                    domain, flag, path, secure, expiry, name, value = parts[:7]
                    # yt-dlp жестко требует табы
                    f.write(f"{domain}\t{flag}\t{path}\t{secure}\t{expiry}\t{name}\t{value}\n")
        opts["cookiefile"] = cookie_path

    job.log("Куки записаны. Извлекаю данные...")
    
    # 2. yt-dlp качает список лайков
    try:
        with yt_dlp.YoutubeDL(opts) as y:
            info = y.extract_info(url, download=False)
    except Exception as e:
        raise RuntimeError(f"Ошибка извлечения: {e}")
        
    if not info:
        raise RuntimeError("Не удалось извлечь данные.")
        
    entries = [e for e in (info.get("entries") or [info]) if e]
    job.total = len(entries)

    job.log(f"Найдено {job.total} треков. Сохраняю...")

    # 3. Проходимся по трекам
    for i, e in enumerate(entries):
        success = False
        retries = 0
        while not success and retries < 5:
            try:
                full = e
                if e.get("_type") == "url" or not e.get("uploader"):
                    o2 = {k: v for k, v in opts.items() if k != "extract_flat"}
                    with yt_dlp.YoutubeDL(o2) as y:
                        full = y.extract_info(e.get("url") or e.get("webpage_url"), download=False) or e
                
                upsert({
                    "source": "soundcloud",
                    "source_id": full.get("id") or e.get("id") or e.get("url"),
                    "title": full.get("title") or e.get("title") or "Untitled",
                    "artist": full.get("uploader") or full.get("artist") or e.get("uploader"),
                    "genre": full.get("genre") or e.get("genre"),
                    "duration": full.get("duration") or e.get("duration"),
                    "url": full.get("webpage_url") or e.get("url"),
                    "artwork_url": full.get("thumbnail") or e.get("thumbnail"),
                })
                success = True
                time.sleep(1.5)
            except Exception as ex:
                if "429" in str(ex) or "Too Many Requests" in str(ex):
                    job.log(f"Бан от SoundCloud (429). Жду 20 секунд...")
                    time.sleep(20)
                    retries += 1
                else:
                    job.log(f"skip {i}: {ex}")
                    success = True
                    time.sleep(1.5)
                    
        job.done = i + 1
    job.log("готово")

STREAM_CACHE = {}
def resolve(t):
    if t.get("local_path") and os.path.exists(t["local_path"]):
        return ("file", t["local_path"])
    hit = STREAM_CACHE.get(t["id"])
    if hit and hit[1] > time.time():
        return ("url", hit[0])
    if not t.get("url"): return (None, None)
    
    try:
        with yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True, "skip_download": True}) as y:
            info = y.extract_info(t["url"], download=False)
        if info:
            direct = info.get("url")
            if not direct:
                fmts = [f for f in (info.get("formats") or []) if f.get("url") and f.get("acodec") not in (None, "none")]
                if fmts:
                    fmts.sort(key=lambda f: f.get("abr") or 0, reverse=True)
                    direct = fmts[0]["url"]
            if direct:
                STREAM_CACHE[t["id"]] = (direct, time.time() + 3600)
                return ("url", direct)
    except Exception as e:
        print(f"DRM/Skip error for {t['id']}: {e}")
        return (None, None)
    return (None, None)

def tg_import(token, chat_id, job):
    base = f"https://api.telegram.org/bot{token}"
    offset = 0
    added = 0
    while True:
        r = requests.get(f"{base}/getUpdates", params={"offset": offset, "timeout": 5}, timeout=15).json()
        if not r.get("ok"): raise RuntimeError(r)
        ups = r.get("result", [])
        if not ups: break
        job.total = len(ups)
        for u in ups:
            offset = u["update_id"] + 1
            msg = u.get("message") or u.get("channel_post") or {}
            if str(msg.get("chat", {}).get("id")) != str(chat_id): 
                job.done += 1; continue
            audio = msg.get("audio") or msg.get("voice") or msg.get("document")
            if not audio: job.done += 1; continue
            if msg.get("document") and not (msg["document"].get("mime_type", "").startswith("audio/")):
                job.done += 1; continue
            fid = audio["file_id"]
            f = requests.get(f"{base}/getFile", params={"file_id": fid}).json()
            if not f.get("ok"): job.done += 1; continue
            path = f["result"]["file_path"]
            data = requests.get(f"https://api.telegram.org/file/bot{token}/{path}").content
            ext = os.path.splitext(path)[1] or ".mp3"
            dest = os.path.join(CACHE, f"tg_{hashlib.md5(fid.encode()).hexdigest()[:12]}{ext}")
            open(dest, "wb").write(data)
            upsert({
                "source": "telegram",
                "source_id": fid,
                "title": audio.get("title") or audio.get("file_name") or "Untitled",
                "artist": audio.get("performer"),
                "duration": audio.get("duration"),
                "local_path": dest,
            })
            added += 1
            job.done += 1
    job.log(f"добавлено {added}")

@app.route("/api/tracks")
def api_tracks():
    c = db()
    q = request.args.get("q", "")
    artist = request.args.get("artist", "")
    genre = request.args.get("genre", "")
    sort = request.args.get("sort", "title")
    asc = request.args.get("asc") == "1"
    allowed = {"title", "artist", "genre", "duration", "added_at"}
    sort = sort if sort in allowed else "title"
    wh, p = [], []
    if q:
        wh.append("(title LIKE ? OR artist LIKE ? OR genre LIKE ?)")
        p += [f"%{q}%"] * 3
    if artist: wh.append("artist=?"); p.append(artist)
    if genre: wh.append("genre=?"); p.append(genre)
    sql = "SELECT * FROM tracks"
    if wh: sql += " WHERE " + " AND ".join(wh)
    sql += f" ORDER BY {sort} {'ASC' if asc else 'DESC'}, id DESC"
    return jsonify([dict(r) for r in c.execute(sql, p).fetchall()])

@app.route("/api/facets")
def api_facets():
    c = db()
    return jsonify({
        "artists": [dict(r) for r in c.execute("SELECT artist,COUNT(*) n FROM tracks WHERE artist<>'' AND artist IS NOT NULL GROUP BY artist ORDER BY n DESC")],
        "genres":  [dict(r) for r in c.execute("SELECT genre,COUNT(*) n FROM tracks WHERE genre<>'' AND genre IS NOT NULL GROUP BY genre ORDER BY n DESC")],
        "stats": {"tracks": c.execute("SELECT COUNT(*) n FROM tracks").fetchone()["n"]},
    })

@app.route("/api/import/sc", methods=["POST"])
def api_import_sc():
    b = request.json or {}
    url = (b.get("url") or "").strip()
    if not url: abort(400)
    j = spawn(Job("sc"), sc_import, url, b.get("cookies", ""))
    return jsonify({"job": j.id})

@app.route("/api/import/tg", methods=["POST"])
def api_import_tg():
    b = request.json or {}
    token, chat = b.get("token", "").strip(), b.get("chat_id", "").strip()
    if not token or not chat: abort(400)
    j = spawn(Job("tg"), tg_import, token, chat)
    return jsonify({"job": j.id})

@app.route("/api/jobs/<jid>")
def api_job(jid):
    j = JOBS.get(jid)
    if not j: abort(404)
    return jsonify(j.as_dict())

@app.route("/api/stream/<int:tid>")
def api_stream(tid):
    c = db()
    r = c.execute("SELECT * FROM tracks WHERE id=?", (tid,)).fetchone()
    if not r: abort(404)
    t = dict(r)
    kind, val = resolve(t)
    if kind == "file":
        return send_file(val, conditional=True)
    if kind == "url":
        h = {"User-Agent": "Mozilla/5.0"}
        rng = request.headers.get("Range")
        if rng: h["Range"] = rng
        try:
            up = requests.get(val, headers=h, stream=True, timeout=30)
            def gen():
                for ch in up.iter_content(65536):
                    if ch: yield ch
            hdr = {"Content-Type": up.headers.get("Content-Type", "audio/mpeg"),
                   "Accept-Ranges": "bytes"}
            for k in ("Content-Length", "Content-Range"):
                if k in up.headers: hdr[k] = up.headers[k]
            return Response(gen(), status=up.status_code, headers=hdr)
        except:
            abort(502)
    abort(502)

MANIFEST = {
    "name": "SCPlayer", "short_name": "SCPlayer",
    "start_url": "/", "display": "standalone",
    "background_color": "#0e0e11", "theme_color": "#ff5500",
    "icons": [
        {"src": "/icon-192.png", "sizes": "192x192", "type": "image/png"},
        {"src": "/icon-512.png", "sizes": "512x512", "type": "image/png"},
    ],
}

@app.route("/manifest.json")
def manifest():
    return jsonify(MANIFEST)

@app.route("/sw.js")
def sw():
    return Response("self.addEventListener('fetch',()=>{});", mimetype="application/javascript")

@app.route("/icon-192.png")
def icon192():
    from PIL import Image, ImageDraw
    img = Image.new("RGB", (192, 192), (255, 85, 0))
    ImageDraw.Draw(img).text((60, 80), "SC", fill="white")
    buf = io.BytesIO(); img.save(buf, "PNG"); buf.seek(0)
    return send_file(buf, mimetype="image/png")

@app.route("/icon-512.png")
def icon512():
    from PIL import Image, ImageDraw
    img = Image.new("RGB", (512, 512), (255, 85, 0))
    ImageDraw.Draw(img).text((180, 220), "SC", fill="white")
    buf = io.BytesIO(); img.save(buf, "PNG"); buf.seek(0)
    return send_file(buf, mimetype="image/png")

INDEX_HTML = r"""<!DOCTYPE html>
<html lang="ru">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1,viewport-fit=cover">
<meta name="theme-color" content="#ff5500">
<meta name="apple-mobile-web-app-capable" content="yes">
<link rel="manifest" href="/manifest.json">
<link rel="apple-touch-icon" href="/icon-192.png">
<title>SCPlayer</title>
<style>
*{box-sizing:border-box;margin:0;padding:0;-webkit-tap-highlight-color:transparent}
:root{--bg:#0e0e11;--panel:#17171c;--line:#26262e;--fg:#e8e8ee;--dim:#8b8b98;--acc:#ff5500}
body{background:var(--bg);color:var(--fg);font:15px/1.4 -apple-system,"Segoe UI",Roboto,sans-serif;
  height:100dvh;overflow:hidden;display:flex;flex-direction:column;padding-bottom:env(safe-area-inset-bottom)}
#top{padding:10px 12px;background:var(--panel);border-bottom:1px solid var(--line);display:flex;gap:8px}
#search{flex:1;padding:10px 12px;background:#0b0b0e;color:var(--fg);border:1px solid var(--line);
  border-radius:10px;font-size:16px}
#filters{display:flex;gap:6px;overflow-x:auto;padding:8px 12px;border-bottom:1px solid var(--line);
  background:var(--panel);scrollbar-width:none}
#filters::-webkit-scrollbar{display:none}
.chip{white-space:nowrap;padding:6px 12px;background:#202028;border:1px solid var(--line);
  border-radius:999px;font-size:13px;color:var(--fg);cursor:pointer}
.chip.on{background:var(--acc);border-color:var(--acc)}
#list{flex:1;overflow-y:auto;-webkit-overflow-scrolling:touch}
.row{display:grid;grid-template-columns:36px 1fr 56px;gap:10px;padding:10px 14px;
  border-bottom:1px solid #1c1c22;cursor:pointer;align-items:center}
.row:active{background:#1a1a20}
.row.playing{background:#241408}
.row .i{color:var(--dim);text-align:right;font-size:13px}
.row .t{overflow:hidden}
.row .t .tt{white-space:nowrap;overflow:hidden;text-overflow:ellipsis;font-size:15px}
.row .t .aa{color:var(--dim);font-size:12px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.row .d{color:var(--dim);font-size:12px;text-align:right}
#player{background:var(--panel);border-top:1px solid var(--line);padding:8px 12px}
#np{display:flex;justify-content:space-between;margin-bottom:6px;gap:8px}
#np-title{font-weight:600;font-size:14px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;flex:1}
#np-artist{color:var(--dim);font-size:12px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;max-width:45%}
#ctrls{display:flex;align-items:center;gap:6px}
.ctl{background:none;border:none;color:var(--fg);font-size:22px;cursor:pointer;padding:6px 10px;border-radius:8px}
.ctl:active{background:#242430}
#play{color:var(--acc);font-size:26px}
#seek{flex:1;accent-color:var(--acc);height:20px}
#time{color:var(--dim);font-size:12px;min-width:38px;text-align:right}
#bottom{display:flex;gap:6px;padding:8px 12px;border-top:1px solid var(--line);background:#111116}
#bottom button{flex:1;padding:10px;background:#202028;color:var(--fg);border:1px solid var(--line);
  border-radius:10px;font-size:13px;cursor:pointer}
#bottom button:active{background:#2a2a32}
#modal{position:fixed;inset:0;background:#000a;display:none;align-items:center;justify-content:center;
  padding:16px;z-index:100}
#modal.on{display:flex}
.box{background:var(--panel);border:1px solid var(--line);border-radius:14px;padding:18px;width:100%;
  max-width:460px;max-height:88vh;overflow-y:auto}
.box h3{margin-bottom:12px;font-size:16px}
.box label{display:block;font-size:12px;color:var(--dim);margin:10px 0 4px}
.box input,.box select,.box textarea{width:100%;padding:10px;background:#0b0b0e;color:var(--fg);
  border:1px solid var(--line);border-radius:10px;font-size:15px;font-family:inherit}
.box textarea{min-height:80px;resize:vertical}
.box .hint{font-size:11px;color:var(--dim);margin-top:6px;line-height:1.4}
.box .row2{display:flex;gap:8px;margin-top:14px}
.box .row2 button{flex:1;padding:11px;border-radius:10px;border:1px solid var(--line);background:#202028;
  color:var(--fg);font-size:14px;cursor:pointer}
.box .row2 button.pri{background:var(--acc);border-color:var(--acc);color:white}
.log{background:#0b0b0e;border:1px solid var(--line);border-radius:8px;padding:8px;font-size:11px;
  max-height:140px;overflow:auto;margin-top:10px;white-space:pre-wrap;display:none}
.empty{padding:60px 20px;text-align:center;color:var(--dim)}
</style>
</head>
<body>
<div id="top">
  <input id="search" placeholder="поиск" autocomplete="off">
</div>
<div id="filters"></div>
<div id="list"></div>
<div id="player">
  <div id="np"><div id="np-title">—</div><div id="np-artist"></div></div>
  <div id="ctrls">
    <button class="ctl" id="prev">⏮</button>
    <button class="ctl" id="play">▶</button>
    <button class="ctl" id="next">⏭</button>
    <input id="seek" type="range" min="0" max="1000" value="0">
    <span id="time">0:00</span>
  </div>
</div>
<div id="bottom">
  <button id="btn-sc">+ SoundCloud</button>
  <button id="btn-tg">+ Telegram</button>
</div>
<audio id="audio" preload="metadata"></audio>

<div id="modal">
  <div class="box" id="box"></div>
</div>

<script>
const $=s=>document.querySelector(s), audio=$('#audio');
const state={tracks:[],queue:[],qi:-1,shuffle:true,f:{q:'',artist:'',genre:''},sort:'title',asc:true};
const fmt=s=>{s=Math.round(s||0);return Math.floor(s/60)+':'+String(s%60).padStart(2,'0')};
const esc=s=>String(s||'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));

async function api(p,o){const r=await fetch(p,o);if(!r.ok)throw new Error(await r.text());return r.json()}

async function loadFacets(){
  const f=await api('/api/facets');
  const html=[];
  html.push(`<div class="chip ${!state.f.artist&&!state.f.genre?'on':''}" data-k="clear">все</div>`);
  f.genres.slice(0,8).forEach(g=>html.push(`<div class="chip ${state.f.genre===g.genre?'on':''}" data-k="genre" data-v="${esc(g.genre)}">${esc(g.genre)} <span style="opacity:.5">${g.n}</span></div>`));
  f.artists.slice(0,8).forEach(a=>html.push(`<div class="chip ${state.f.artist===a.artist?'on':''}" data-k="artist" data-v="${esc(a.artist)}">${esc(a.artist)} <span style="opacity:.5">${a.n}</span></div>`));
  $('#filters').innerHTML=html.join('');
  $('#filters').querySelectorAll('.chip').forEach(el=>el.onclick=()=>{
    const k=el.dataset.k;
    if(k==='clear'){state.f.artist='';state.f.genre=''}
    else if(k==='artist'){state.f.artist=state.f.artist===el.dataset.v?'':el.dataset.v}
    else{state.f.genre=state.f.genre===el.dataset.v?'':el.dataset.v}
    loadFacets();loadTracks();
  });
}

async function loadTracks(){
  const p=new URLSearchParams();
  if(state.f.q)p.set('q',state.f.q);
  if(state.f.artist)p.set('artist',state.f.artist);
  if(state.f.genre)p.set('genre',state.f.genre);
  p.set('sort',state.sort);p.set('asc',state.asc?'1':'0');
  state.tracks=await api('/api/tracks?'+p);
  render();
}

function render(){
  const l=$('#list');
  if(!state.tracks.length){l.innerHTML='<div class="empty">пусто. нажми + SoundCloud</div>';return}
  l.innerHTML=state.tracks.map((t,i)=>`
    <div class="row ${state.queue[state.qi]?.id===t.id?'playing':''}" data-id="${t.id}">
      <div class="i">${i+1}</div>
      <div class="t"><div class="tt">${esc(t.title)}</div><div class="aa">${esc(t.artist||'—')}${t.genre?' · '+esc(t.genre):''}</div></div>
      <div class="d">${fmt(t.duration)}</div>
    </div>`).join('');
  l.querySelectorAll('.row').forEach(el=>el.onclick=()=>playFrom(Number(el.dataset.id)));
}

function buildQueue(startId){
  state.queue=state.tracks.slice();
  if(state.shuffle)for(let i=state.queue.length-1;i>0;i--){const j=Math.random()*(i+1)|0;[state.queue[i],state.queue[j]]=[state.queue[j],state.queue[i]]}
  state.qi=state.queue.findIndex(t=>t.id===startId);
  if(state.qi<0)state.qi=0;
}

function playFrom(id){buildQueue(id);playCurrent()}

function playCurrent(){
  const t=state.queue[state.qi];if(!t)return;
  audio.src='/api/stream/'+t.id;
  audio.play().catch(e=>console.error(e));
  $('#np-title').textContent=t.title;
  $('#np-artist').textContent=t.artist||'';
  document.title=t.title+' — SCPlayer';
  render();
}

$('#play').onclick=()=>{
  if(!state.queue.length){if(state.tracks.length)playFrom(state.tracks[0].id);return}
  if(audio.paused)audio.play();else audio.pause();
};
$('#next').onclick=()=>{if(!state.queue.length)return;state.qi=(state.qi+1)%state.queue.length;playCurrent()};
$('#prev').onclick=()=>{if(!state.queue.length)return;state.qi=(state.qi-1+state.queue.length)%state.queue.length;playCurrent()};
audio.onended=()=>$('#next').click();
audio.onplay=()=>$('#play').textContent='⏸';
audio.onpause=()=>$('#play').textContent='▶';
audio.ontimeupdate=()=>{if(audio.duration){$('#seek').value=audio.currentTime/audio.duration*1000;$('#time').textContent=fmt(audio.currentTime)}};
$('#seek').oninput=e=>{if(audio.duration)audio.currentTime=e.target.value/1000*audio.duration};

let st;$('#search').oninput=e=>{clearTimeout(st);st=setTimeout(()=>{state.f.q=e.target.value.trim();loadTracks()},250)};

function openModal(html){$('#box').innerHTML=html;$('#modal').classList.add('on')}
window.closeModal=()=>{$('#modal').classList.remove('on')}

$('#btn-sc').onclick=()=>{
  openModal(`
    <h3>Импорт SoundCloud</h3>
    <label>Ссылка на лайки</label>
    <input id="sc-url" placeholder="https://soundcloud.com/твой_ник/likes">
    <label>Cookies (из расширения)</label>
    <textarea id="sc-ck" placeholder="# Netscape HTTP Cookie File..."></textarea>
    <div class="hint">Поставь расширение <b>Get cookies.txt LOCALLY</b>. Зайди на SoundCloud, нажми Export, открой файл блокнотом и скопируй ВЕСЬ текст.</div>
    <div class="log" id="sc-log"></div>
    <div class="row2"><button onclick="closeModal()">Отмена</button><button class="pri" onclick="startScImport()">Импорт</button></div>
  `);
};

window.startScImport = async () => {
  const url=$('#sc-url').value.trim();if(!url)return alert('Нужна ссылка');
  const cookies=$('#sc-ck').value.trim();
  try {
    const {job}=await api('/api/import/sc',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({url,cookies})});
    poll(job,$('#sc-log'));
  } catch(e) { alert('Ошибка: ' + e.message); }
};

$('#btn-tg').onclick=()=>{
  openModal(`
    <h3>Импорт Telegram</h3>
    <div class="hint" style="margin-bottom:10px">Создай бота: @BotFather в Telegram → /newbot → получишь токен. Потом напиши боту любое сообщение.</div>
    <label>Токен бота</label>
    <input id="tg-token" placeholder="123456:ABC-DEF...">
    <label>ID чата</label>
    <input id="tg-chat" placeholder="-100123456789 или твой user_id">
    <div class="log" id="tg-log"></div>
    <div class="row2"><button onclick="closeModal()">Отмена</button><button class="pri" onclick="startTgImport()">Импорт</button></div>
  `);
};

window.startTgImport = async () => {
  const token=$('#tg-token').value.trim(),chat=$('#tg-chat').value.trim();
  if(!token||!chat)return alert('Нужен токен и ID');
  try {
    const {job}=await api('/api/import/tg',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({token,chat_id:chat})});
    poll(job,$('#tg-log'));
  } catch(e) { alert('Ошибка: ' + e.message); }
};

async function poll(jid,el){
  el.style.display='block';
  while(true){
    const j=await api('/api/jobs/'+jid);
    el.textContent=j.logs.join('\\n');el.scrollTop=el.scrollHeight;
    if(j.status==='done'||j.status==='error'){await loadFacets();await loadTracks();setTimeout(closeModal,700);return}
    await new Promise(r=>setTimeout(r,700));
  }
}

if('serviceWorker' in navigator)navigator.serviceWorker.register('/sw.js');
loadFacets();loadTracks();
</script>
</body>
</html>
"""

@app.route("/")
def index():
    return INDEX_HTML

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port, threaded=True)
