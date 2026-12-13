import os, re, json, time, uuid, threading, sqlite3, hashlib, io
from flask import Flask, request, jsonify, send_file, Response, abort
import requests

app = Flask(__name__)
DB = os.environ.get("SCPLAYER_DB", "/app/library.db")
CACHE = "/app/cache"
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
    if not m: raise RuntimeError("Неверная ссылка")
    user = m.group(1)
    
    headers = {"User-Agent": "Mozilla/5.0"}
    if cookies_text:
        clean = ""
        for line in cookies_text.splitlines():
            if line.strip() and not line.startswith("#"):
                parts = line.split("\t")
                if len(parts) >= 7: clean += f"{parts[5]}={parts[6]}; "
        headers["Cookie"] = clean

    job.log("Получаю ключ SoundCloud...")
    html = requests.get("https://soundcloud.com/", headers=headers, timeout=10).text
    scripts = re.findall(r'src="(https://a-v2\.sndcdn\.com/assets/[^"]+\.js)"', html)
    client_id = None
    for script in reversed(scripts):
        js = requests.get(script, timeout=10).text
        cm = re.search(r'client_id:"([a-zA-Z0-9]{32})"', js)
        if cm: client_id = cm.group(1); break
        
    if not client_id: raise RuntimeError("Ошибка ключа")

    job.log("Загружаю список треков через API...")
    api_url = f"https://api-v2.soundcloud.com/users/{user}/likes?client_id={client_id}&limit=200"
    r = requests.get(api_url, headers=headers, timeout=15)
    if r.status_code != 200: raise RuntimeError(f"Ошибка API ({r.status_code})")
    
    entries = r.json().get("collection", [])
    job.total = len(entries)
    job.log(f"Найдено {job.total} треков. Сохраняю в базу...")

    for i, item in enumerate(entries):
        track = item.get("track") or item
        if not track or track.get("kind") != "track": continue

        upsert({
            "source": "soundcloud",
            "source_id": track.get("id"),
            "title": track.get("title", "Untitled"),
            "artist": track.get("user", {}).get("username"),
            "genre": track.get("genre"),
            "duration": track.get("duration", 0) / 1000.0,
            "url": track.get("permalink_url"),
        })
        job.done = i + 1
        time.sleep(0.05)
        
    job.log("База обновлена! Треки готовы к прослушиванию.")

def tg_import(token, chat_id, job):
    base = f"https://api.telegram.org/bot{token}"
    offset = 0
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
            job.done += 1
    job.log("Telegram импортирован")

@app.route("/api/tracks")
def api_tracks():
    c = db()
    q = request.args.get("q", "")
    sort = request.args.get("sort", "title")
    asc = request.args.get("asc") == "1"
    wh, p = [], []
    if q:
        wh.append("(title LIKE ? OR artist LIKE ?)")
        p += [f"%{q}%"] * 2
    sql = "SELECT * FROM tracks"
    if wh: sql += " WHERE " + " AND ".join(wh)
    sql += f" ORDER BY {sort} {'ASC' if asc else 'DESC'}, id DESC"
    return jsonify([dict(r) for r in c.execute(sql, p).fetchall()])

@app.route("/api/facets")
def api_facets():
    c = db()
    return jsonify({
        "artists": [dict(r) for r in c.execute("SELECT artist,COUNT(*) n FROM tracks WHERE artist<>'' AND artist IS NOT NULL GROUP BY artist ORDER BY n DESC")],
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
    if t.get("local_path") and os.path.exists(t["local_path"]):
        return send_file(t["local_path"], conditional=True)
    abort(404)

@app.route("/")
def index():
    return INDEX_HTML

MANIFEST = {
    "name": "SCPlayer", "short_name": "SCPlayer", "start_url": "/",
    "display": "standalone", "background_color": "#0e0e11", "theme_color": "#ff5500",
    "icons": [{"src": "/icon-192.png", "sizes": "192x192", "type": "image/png"}],
}
@app.route("/manifest.json")
def manifest(): return jsonify(MANIFEST)

@app.route("/sw.js")
def sw(): return Response("self.addEventListener('fetch',()=>{});", mimetype="application/javascript")

@app.route("/icon-192.png")
def icon192():
    from PIL import Image, ImageDraw
    img = Image.new("RGB", (192, 192), (255, 85, 0))
    ImageDraw.Draw(img).text((60, 80), "SC", fill="white")
    buf = io.BytesIO(); img.save(buf, "PNG"); buf.seek(0)
    return send_file(buf, mimetype="image/png")

INDEX_HTML = r"""<!DOCTYPE html>
<html lang="ru">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1,viewport-fit=cover">
<title>SCPlayer</title>
<link rel="manifest" href="/manifest.json">
<style>
*{box-sizing:border-box;margin:0;padding:0;-webkit-tap-highlight-color:transparent}
:root{--bg:#0e0e11;--panel:#17171c;--line:#26262e;--fg:#e8e8ee;--dim:#8b8b98;--acc:#ff5500}
body{background:var(--bg);color:var(--fg);font:15px/1.4 sans-serif;height:100dvh;display:flex;flex-direction:column}
#top{padding:10px;background:var(--panel);border-bottom:1px solid var(--line)}
#search{width:100%;padding:10px;background:#0b0b0e;color:var(--fg);border:1px solid var(--line);border-radius:10px;font-size:16px}
#list{flex:1;overflow-y:auto}
.row{display:grid;grid-template-columns:36px 1fr;gap:10px;padding:10px 14px;border-bottom:1px solid #1c1c22;align-items:center}
.row:active{background:#1a1a20}
.row.playing{background:#241408; border-left: 3px solid var(--acc)}
.row .i{color:var(--dim);text-align:right;font-size:13px}
.row .t{overflow:hidden}
.row .t .tt{white-space:nowrap;overflow:hidden;text-overflow:ellipsis;font-size:15px}
.row .t .aa{color:var(--dim);font-size:12px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
#player{background:var(--panel);border-top:1px solid var(--line);padding:8px 12px;padding-bottom:calc(8px + env(safe-area-inset-bottom))}
#np{display:flex;justify-content:space-between;margin-bottom:6px}
#np-title{font-weight:600;font-size:14px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
#bottom{display:flex;gap:6px;padding:8px 12px;border-top:1px solid var(--line)}
#bottom button{flex:1;padding:10px;background:#202028;color:var(--fg);border:1px solid var(--line);border-radius:10px;font-size:13px}
</style>
</head>
<body>
<div id="top"><input id="search" placeholder="поиск" autocomplete="off"></div>
<div id="list"></div>
<div id="player">
  <div id="np"><div id="np-title">—</div></div>
  <iframe id="sc-widget" width="100%" height="166" frameborder="0" allow="autoplay" style="border-radius:10px; margin-top:5px;"></iframe>
</div>
<div id="bottom">
  <button id="btn-sc">+ SoundCloud</button>
  <button id="btn-tg">+ Telegram</button>
</div>
<div id="modal" style="position:fixed;inset:0;background:#000a;display:none;align-items:center;justify-content:center;padding:16px;z-index:100">
  <div id="box" style="background:var(--panel);border:1px solid var(--line);border-radius:14px;padding:18px;width:100%;max-width:460px">
  </div>
</div>

<script>
const $=s=>document.querySelector(s);
const state={tracks:[],qi:-1};
const esc=s=>String(s||'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
async function api(p,o){const r=await fetch(p,o);if(!r.ok)throw new Error(await r.text());return r.json()}

async function loadTracks(){
  state.tracks=await api('/api/tracks?q='+encodeURIComponent($('#search').value));
  render();
}

function render(){
  const l=$('#list');
  if(!state.tracks.length){l.innerHTML='<div class="empty">пусто</div>';return}
  l.innerHTML=state.tracks.map((t,i)=>`
    <div class="row ${state.qi===i?'playing':''}" data-idx="${i}">
      <div class="i">${i+1}</div>
      <div class="t">
        <div class="tt">${esc(t.title)}</div>
        <div class="aa">${esc(t.artist||'—')}</div>
      </div>
    </div>`).join('');
  l.querySelectorAll('.row').forEach(el=>el.onclick=()=>playFrom(Number(el.dataset.idx)));
}

function playFrom(idx){
  state.qi = idx;
  const t = state.tracks[idx];
  render();
  $('#np-title').textContent = t.title + (t.artist ? ' — ' + t.artist : '');
  
  // Вставляем нативный виджет SoundCloud
  if (t.source === 'soundcloud' && t.url) {
    const widgetUrl = `https://w.soundcloud.com/player/?url=${encodeURIComponent(t.url)}&color=%23ff5500&auto_play=true&hide_related=true&show_comments=false&show_user=true&show_reposts=false&show_teaser=false`;
    $('#sc-widget').src = widgetUrl;
  } else {
    // Если трек из Telegram, отдаем через наш stream
    $('#sc-widget').src = `/api/stream/${t.id}`; 
  }
}

let st;$('#search').oninput=e=>{clearTimeout(st);st=setTimeout(loadTracks,300)};

function openModal(html){$('#box').innerHTML=html;$('#modal').style.display='flex'}
window.closeModal=()=>{$('#modal').style.display='none'}

$('#btn-sc').onclick=()=>{
  openModal(`
    <h3>Импорт SoundCloud</h3>
    <label style="display:block;font-size:12px;margin:10px 0 4px;color:var(--dim)">Ссылка на лайки</label>
    <input id="sc-url" value="https://soundcloud.com/cekcyaji/likes" style="width:100%;padding:10px;background:#0b0b0e;color:white;border:1px solid var(--line);border-radius:8px;">
    <label style="display:block;font-size:12px;margin:10px 0 4px;color:var(--dim)">Cookies</label>
    <textarea id="sc-ck" placeholder="# Netscape HTTP Cookie File..." style="width:100%;height:100px;padding:10px;background:#0b0b0e;color:white;border:1px solid var(--line);border-radius:8px;"></textarea>
    <div style="margin-top:15px;display:flex;gap:10px">
      <button onclick="closeModal()" style="flex:1;padding:10px;background:#202028;color:white;border:0;border-radius:8px">Отмена</button>
      <button class="pri" onclick="startScImport()" style="flex:1;padding:10px;background:var(--acc);color:white;border:0;border-radius:8px">Импорт</button>
    </div>
  `);
};
window.startScImport = async () => {
  const url=$('#sc-url').value; const cookies=$('#sc-ck').value;
  try {
    const {job}=await api('/api/import/sc',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({url,cookies})});
    closeModal();
    setTimeout(loadTracks, 1500); // Просто обновим список через секунду
  } catch(e) { alert(e.message); }
};

$('#btn-tg').onclick=()=>{
  openModal(`
    <h3>Импорт Telegram</h3>
    <label style="display:block;font-size:12px;margin:10px 0 4px;color:var(--dim)">Токен</label>
    <input id="tg-token" style="width:100%;padding:10px;background:#0b0b0e;color:white;border:1px solid var(--line);border-radius:8px;">
    <label style="display:block;font-size:12px;margin:10px 0 4px;color:var(--dim)">ID чата</label>
    <input id="tg-chat" style="width:100%;padding:10px;background:#0b0b0e;color:white;border:1px solid var(--line);border-radius:8px;">
    <div style="margin-top:15px;display:flex;gap:10px">
      <button onclick="closeModal()" style="flex:1;padding:10px;background:#202028;color:white;border:0;border-radius:8px">Отмена</button>
      <button class="pri" onclick="startTgImport()" style="flex:1;padding:10px;background:var(--acc);color:white;border:0;border-radius:8px">Импорт</button>
    </div>
  `);
};
window.startTgImport = async () => {
  const token=$('#tg-token').value, chat=$('#tg-chat').value;
  try {
    const {job}=await api('/api/import/tg',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({token,chat_id:chat})});
    closeModal();
    alert('Импорт пошел, подожди минуту и обнови');
  } catch(e) { alert(e.message); }
};

loadTracks();
</script>
</body>
</html>
"""

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port, threaded=True)
