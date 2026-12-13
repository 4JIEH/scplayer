import os, re, json, time, uuid, threading, sqlite3, hashlib, io
from flask import Flask, request, jsonify, send_file, Response, abort
import requests, yt_dlp

app = Flask(__name__)
DB = os.environ.get("SCPLAYER_DB", "/app/library.db")
CACHE = "/app/cache"
os.makedirs(CACHE, exist_ok=True)
_local = threading.local()

INDEX_HTML = r"""<!DOCTYPE html>
<html lang="ru">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1,viewport-fit=cover">
<title>SCPlayer</title>
<link rel="manifest" href="/manifest.json">
<style>
*{box-sizing:border-box;margin:0;padding:0;-webkit-tap-highlight-color:transparent}
:root{--bg:#0e0e11;--panel:#17171c;--line:#26262e;--fg:#e8e8ee;--dim:#8b8b98;--acc:#ff5500;--hover:#202028}
body{background:var(--bg);color:var(--fg);font:14px/1.4 -apple-system,"Segoe UI",Roboto,sans-serif;height:100dvh;display:flex;overflow:hidden;padding-bottom:180px}
#sidebar{width:240px;background:var(--panel);border-right:1px solid var(--line);display:flex;flex-direction:column;flex-shrink:0}
.logo{padding:20px;font-size:20px;font-weight:800;color:var(--acc);border-bottom:1px solid var(--line);letter-spacing:1px}
.nav{padding:10px;overflow-y:auto;flex:1}
.nav-item{padding:10px 12px;border-radius:8px;cursor:pointer;color:var(--dim);display:flex;align-items:center;gap:10px;margin-bottom:4px;transition:0.2s}
.nav-item:hover,.nav-item.active{background:var(--hover);color:var(--fg)}
.nav-item.active{font-weight:600;color:var(--acc)}
.nav-title{font-size:11px;text-transform:uppercase;letter-spacing:1px;color:var(--dim);margin:15px 12px 5px;font-weight:700}
#main{flex:1;display:flex;flex-direction:column;overflow:hidden}
#header{padding:15px 20px;border-bottom:1px solid var(--line);display:flex;align-items:center;gap:15px;background:var(--bg)}
#search{flex:1;padding:12px 16px;background:var(--panel);color:var(--fg);border:1px solid var(--line);border-radius:24px;font-size:15px;outline:none;transition:0.2s}
#search:focus{border-color:var(--acc)}
.btn{background:var(--acc);color:#fff;border:none;padding:10px 20px;border-radius:24px;font-size:14px;font-weight:600;cursor:pointer;transition:0.2s}
.btn:hover{filter:brightness(1.1)}
.btn-ghost{background:var(--panel);border:1px solid var(--line);color:var(--fg)}
.btn-ghost:hover{background:var(--hover)}
#content{flex:1;overflow-y:auto;padding:20px}
.track-list{display:flex;flex-direction:column}
.track{display:grid;grid-template-columns:40px 1fr 100px 60px;align-items:center;gap:15px;padding:10px 15px;border-radius:8px;cursor:pointer;transition:0.2s;border-bottom:1px solid transparent}
.track:hover{background:var(--hover)}
.track.playing{background:rgba(255,85,0,0.1);border-bottom:1px solid var(--line)}
.track-idx{color:var(--dim);text-align:right;font-size:13px}
.track.playing .track-idx{color:var(--acc);font-weight:bold}
.track-info{overflow:hidden}
.track-title{font-weight:600;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;font-size:15px}
.track-artist{color:var(--dim);font-size:12px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.track-actions{display:flex;justify-content:flex-end;gap:10px;opacity:0;transition:0.2s}
.track:hover .track-actions{opacity:1}
.icon-btn{background:none;border:none;color:var(--dim);cursor:pointer;font-size:16px;padding:5px}
.icon-btn:hover{color:var(--acc)}
#player{position:fixed;bottom:0;left:0;right:0;background:var(--panel);border-top:1px solid var(--line);z-index:100;display:flex;justify-content:center;padding:10px}
iframe{width:100%;max-width:800px;height:166px;border:none;border-radius:12px;box-shadow:0 4px 20px rgba(0,0,0,0.5)}
#modal{position:fixed;inset:0;background:rgba(0,0,0,0.7);backdrop-filter:blur(5px);display:none;align-items:center;justify-content:center;z-index:200}
.modal-content{background:var(--panel);border:1px solid var(--line);border-radius:16px;padding:25px;width:100%;max-width:400px}
.modal-content h3{margin-bottom:15px;font-size:18px}
.input-group{margin-bottom:15px}
.input-group label{display:block;font-size:12px;color:var(--dim);margin-bottom:5px}
.input-group input,.input-group textarea{width:100%;padding:12px;background:var(--bg);color:var(--fg);border:1px solid var(--line);border-radius:8px;font-family:inherit;font-size:14px}
.input-group textarea{height:100px;resize:none}
.modal-actions{display:flex;gap:10px;justify-content:flex-end;margin-top:20px}
.empty{padding:50px;text-align:center;color:var(--dim)}
</style>
</head>
<body>
<div id="sidebar">
  <div class="logo">SCPlayer</div>
  <div class="nav" id="nav">
    <div class="nav-item active" data-view="likes">❤️ Мои лайки</div>
    <div class="nav-title">Плейлисты</div>
    <div id="playlists"></div>
    <div class="nav-item" onclick="createPlaylist()" style="color:var(--acc)">+ Создать плейлист</div>
    <div class="nav-title">Система</div>
    <div class="nav-item" onclick="importModal()">📥 Импорт лайков</div>
  </div>
</div>

<div id="main">
  <div id="header">
    <input id="search" placeholder="Поиск треков (SoundCloud)..." autocomplete="off">
    <button class="btn btn-ghost" id="shuffle-btn" onclick="toggleShuffle()">🔀 Рандом: Выкл</button>
  </div>
  <div id="content">
    <div class="track-list" id="list"></div>
  </div>
</div>

<div id="player">
  <iframe id="sc-widget" allow="autoplay"></iframe>
</div>

<div id="modal">
  <div class="modal-content" id="modal-box"></div>
</div>

<script>
const $=s=>document.querySelector(s);
const state={tracks:[], currentView:'likes', currentPlaylistId:null, qi:-1, shuffle:false, isSearch:false};
const esc=s=>String(s||'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
async function api(p,o){const r=await fetch(p,o);if(!r.ok)throw new Error(await r.text());return r.json()}

async function loadPlaylists(){
  const pls = await api('/api/playlists');
  $('#playlists').innerHTML = pls.map(p=>`
    <div class="nav-item" data-view="playlist" data-id="${p.id}" onclick="loadPlaylist(${p.id})">
      🎵 ${esc(p.name)}
    </div>
  `).join('');
}

async function loadLikes(){
  state.currentView = 'likes';
  state.isSearch = false;
  setActiveNav('likes');
  state.tracks = await api('/api/tracks');
  render();
}

async function loadPlaylist(id){
  state.currentView = 'playlist';
  state.currentPlaylistId = id;
  state.isSearch = false;
  setActiveNav('playlist', id);
  state.tracks = await api('/api/playlists/'+id);
  render();
}

function setActiveNav(view, id=null){
  document.querySelectorAll('.nav-item').forEach(el=>{
    el.classList.remove('active');
    if(el.dataset.view === view && (view !== 'playlist' || Number(el.dataset.id) === id)) {
      el.classList.add('active');
    }
  });
}

function render(){
  const l=$('#list');
  if(!state.tracks.length){l.innerHTML='<div class="empty">Пусто. Загрузи лайки или найди новые треки.</div>';return}
  
  l.innerHTML=state.tracks.map((t,i)=>`
    <div class="track ${state.qi===i?'playing':''}" onclick="playFrom(${i})">
      <div class="track-idx">${state.qi===i?'▶':i+1}</div>
      <div class="track-info">
        <div class="track-title">${esc(t.title)}</div>
        <div class="track-artist">${esc(t.artist||'Неизвестен')}</div>
      </div>
      <div style="color:var(--dim);font-size:12px">${state.isSearch?'Найдено':'В библиотеке'}</div>
      <div class="track-actions">
        <button class="icon-btn" onclick="event.stopPropagation(); addTrackMenu(${i})" title="Добавить в плейлист">➕</button>
      </div>
    </div>`).join('');
}

function playFrom(idx){
  state.qi = idx;
  const t = state.tracks[idx];
  render();
  
  if (t.url && t.url.includes('soundcloud.com')) {
    const widgetUrl = `https://w.soundcloud.com/player/?url=${encodeURIComponent(t.url)}&color=%23ff5500&auto_play=true&hide_related=true&show_comments=false&show_user=true&show_reposts=false&show_teaser=false`;
    $('#sc-widget').src = widgetUrl;
  }
}

function nextTrack(){
  if(state.qi + 1 < state.tracks.length) {
    playFrom(state.qi + 1);
  }
}

function toggleShuffle(){
  state.shuffle = !state.shuffle;
  $('#shuffle-btn').textContent = state.shuffle ? '🔀 Рандом: Вкл' : '🔀 Рандом: Выкл';
  $('#shuffle-btn').style.color = state.shuffle ? 'var(--acc)' : 'var(--fg)';
}

// Поиск новых треков
let st;$('#search').oninput=e=>{
  clearTimeout(st);
  st=setTimeout(async ()=>{
    const q = e.target.value.trim();
    if(!q) { loadLikes(); return; }
    
    state.isSearch = true;
    setActiveNav(null);
    $('#list').innerHTML='<div class="empty">Ищу в SoundCloud...</div>';
    state.tracks = await api('/api/search?q='+encodeURIComponent(q));
    render();
  }, 500);
};

// Модалки
function closeModal(){$('#modal').style.display='none'}
function importModal(){
  $('#modal-box').innerHTML = `
    <h3>Импорт лайков</h3>
    <div class="input-group"><label>Ссылка на профиль</label><input id="sc-url" value="https://soundcloud.com/cekcyaji/likes"></div>
    <div class="input-group"><label>Cookies (для доступа)</label><textarea id="sc-ck" placeholder="Вставь текст из файла cookies.txt..."></textarea></div>
    <div class="modal-actions"><button class="btn btn-ghost" onclick="closeModal()">Отмена</button><button class="btn" onclick="startImport()">Импорт</button></div>
  `;
  $('#modal').style.display='flex';
}

async function startImport(){
  const url=$('#sc-url').value, cookies=$('#sc-ck').value;
  closeModal();
  $('#list').innerHTML='<div class="empty">Импортирую лайки... Это может занять до минуты.</div>';
  try {
    const {job}=await api('/api/import/sc',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({url,cookies})});
    // Ждем завершения
    const check = setInterval(async ()=>{
      const j = await api('/api/jobs/'+job);
      if(j.status==='done'||j.status==='error'){
        clearInterval(check);
        loadLikes();
      }
    }, 1000);
  } catch(e) { alert(e.message); loadLikes(); }
}

async function createPlaylist(){
  const name = prompt('Название плейлиста:');
  if(!name) return;
  await api('/api/playlists', {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({name})});
  loadPlaylists();
}

async function addTrackMenu(idx) {
  const t = state.tracks[idx];
  const pls = await api('/api/playlists');
  if(!pls.length) return alert('Сначала создай плейлист!');
  
  const opts = pls.map((p,i)=>`${i+1}. ${p.name}`).join('\n');
  const choice = prompt(`В какой плейлист добавить?\n\n${opts}`);
  if(!choice) return;
  
  const p = pls[Number(choice)-1];
  if(p) {
    await api(`/api/playlists/${p.id}/add`, {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({track: t})});
    alert('Добавлено в ' + p.name);
  }
}

// Инициализация
loadPlaylists();
loadLikes();
</script>
</body>
</html>
"""

MANIFEST = {
    "name": "SCPlayer", "short_name": "SCPlayer", "start_url": "/",
    "display": "standalone", "background_color": "#0e0e11", "theme_color": "#ff5500",
    "icons": [{"src": "/icon-192.png", "sizes": "192x192", "type": "image/png"}],
}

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
        CREATE TABLE IF NOT EXISTS playlists (
            id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT UNIQUE
        );
        CREATE TABLE IF NOT EXISTS pt (
            pid INTEGER, tid INTEGER, pos INTEGER,
            PRIMARY KEY(pid, tid)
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
        self.status = "running"
        self.logs = []
    def log(self, m): self.logs.append(m)
    def as_dict(self): return {"id": self.id, "status": self.status, "logs": self.logs}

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
    oauth_token = None
    
    if cookies_text:
        for line in cookies_text.splitlines():
            parts = line.split("\t")
            if len(parts) >= 7:
                if parts[5] == "oauth_token":
                    oauth_token = parts[6]
                headers["Cookie"] = headers.get("Cookie", "") + f"{parts[5]}={parts[6]}; "
                
    if not oauth_token:
        raise RuntimeError("Не найден oauth_token в куки!")

    job.log("Получаю ключ SoundCloud...")
    html = requests.get("https://soundcloud.com/", headers=headers, timeout=10).text
    scripts = re.findall(r'src="(https://a-v2\.sndcdn\.com/assets/[^"]+\.js)"', html)
    client_id = None
    for script in reversed(scripts):
        js = requests.get(script, timeout=10).text
        cm = re.search(r'client_id:"([a-zA-Z0-9]{32})"', js)
        if cm: client_id = cm.group(1); break
    if not client_id: raise RuntimeError("Ошибка получения client_id")

    job.log("Загружаю треки через API...")
    api_url = f"https://api-v2.soundcloud.com/users/{user}/likes?client_id={client_id}&limit=200&linked_partitioning=1"
    headers["Authorization"] = f"OAuth {oauth_token}"
    
    all_tracks = []
    while api_url:
        r = requests.get(api_url, headers=headers, timeout=15)
        if r.status_code != 200: raise RuntimeError(f"Ошибка API ({r.status_code})")
        data = r.json()
        all_tracks.extend(data.get("collection", []))
        api_url = data.get("next_href")
        time.sleep(0.5)

    job.log(f"Найдено {len(all_tracks)} треков. Сохраняю...")

    for item in all_tracks:
        track = item.get("track") or item
        if not track or track.get("kind") != "track": continue
        permalink = track.get("permalink_url")
        if not permalink or not permalink.startswith("https://soundcloud.com/"): continue

        upsert({
            "source": "soundcloud",
            "source_id": track.get("id"),
            "title": track.get("title", "Untitled"),
            "artist": track.get("user", {}).get("username"),
            "genre": track.get("genre"),
            "duration": track.get("duration", 0) / 1000.0,
            "url": permalink,
        })
    job.log("готово")

def sc_search(q, job):
    job.log(f"Поиск: {q}")
    opts = {"quiet": True, "no_warnings": True, "skip_download": True, "extract_flat": "in_playlist"}
    with yt_dlp.YoutubeDL(opts) as y:
        info = y.extract_info(f"scsearch15:{q}", download=False)
        
    entries = info.get("entries", [])
    results = []
    for e in entries:
        if not e: continue
        tid = upsert({
            "source": "soundcloud",
            "source_id": e.get("id") or e.get("url"),
            "title": e.get("title", "Untitled"),
            "artist": e.get("uploader") or e.get("artist"),
            "duration": e.get("duration"),
            "url": e.get("webpage_url") or e.get("url"),
        })
        results.append({
            "id": tid, "title": e.get("title"), "artist": e.get("uploader"),
            "url": e.get("webpage_url") or e.get("url")
        })
    return results

@app.route("/api/tracks")
def api_tracks():
    c = db()
    return jsonify([dict(r) for r in c.execute("SELECT * FROM tracks ORDER BY added_at DESC, id DESC").fetchall()])

@app.route("/api/playlists")
def api_playlists():
    c = db()
    return jsonify([dict(r) for r in c.execute("SELECT * FROM playlists").fetchall()])

@app.route("/api/playlists", methods=["POST"])
def api_create_playlist():
    name = request.json.get("name")
    c = db()
    c.execute("INSERT OR IGNORE INTO playlists (name) VALUES (?)", (name,))
    c.commit()
    return jsonify({"ok": True})

@app.route("/api/playlists/<int:pid>")
def api_playlist_tracks(pid):
    c = db()
    sql = "SELECT t.* FROM pt JOIN tracks t ON pt.tid = t.id WHERE pt.pid = ? ORDER BY pt.pos"
    return jsonify([dict(r) for r in c.execute(sql, (pid,)).fetchall()])

@app.route("/api/playlists/<int:pid>/add", methods=["POST"])
def api_playlist_add(pid):
    t = request.json.get("track")
    tid = upsert(t)
    c = db()
    c.execute("INSERT OR IGNORE INTO pt (pid, tid) VALUES (?, ?)", (pid, tid))
    c.commit()
    return jsonify({"ok": True})

@app.route("/api/search")
def api_search():
    q = request.args.get("q")
    job = Job("search")
    try:
        res = sc_search(q, job)
        return jsonify(res)
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@app.route("/api/import/sc", methods=["POST"])
def api_import_sc():
    b = request.json or {}
    j = spawn(Job("sc"), sc_import, b.get("url"), b.get("cookies"))
    return jsonify({"job": j.id})

@app.route("/api/jobs/<jid>")
def api_job(jid):
    j = JOBS.get(jid)
    return jsonify(j.as_dict() if j else {})

@app.route("/")
def index(): return INDEX_HTML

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

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port, threaded=True)
