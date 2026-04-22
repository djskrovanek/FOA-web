from flask import Flask, jsonify, render_template_string
import requests
from bs4 import BeautifulSoup
from datetime import datetime
from collections import deque
import threading
import time
import re
import base64
import os

# ---------------------------------------------------------------
# Konfiguration
# ---------------------------------------------------------------
URL           = "http://192.168.0.2/DE/rm-bus-config.htm"
USERNAME      = "http"
PASSWORD      = "http"
POLL_INTERVAL = 60      # Sekunden zwischen Abfragen
MAX_POINTS    = 1440    # 60 Messungen/h × 24h = 1440 Punkte

# ---------------------------------------------------------------
# Logo laden und als Base64 einbetten
# ---------------------------------------------------------------
LOGO_DIR   = r"C:\Users\divad\Documents\Skylark Energy Solutions LLC\Branding and logo\Final logo designs"
LOGO_STEM  = "skylark_logo_blue"
LOGO_B64   = None
LOGO_MIME  = "image/png"

for ext, mime in [(".png", "image/png"), (".svg", "image/svg+xml"),
                  (".jpg", "image/jpeg"), (".webp", "image/webp")]:
    candidate = os.path.join(LOGO_DIR, LOGO_STEM + ext)
    if os.path.isfile(candidate):
        with open(candidate, "rb") as f:
            LOGO_B64  = base64.b64encode(f.read()).decode("ascii")
        LOGO_MIME = mime
        print(f"[INFO] Logo geladen: {candidate}")
        break

if LOGO_B64 is None:
    print(f"[WARN] Logo nicht gefunden in: {LOGO_DIR}  (Datei: {LOGO_STEM}.*)")
    print("[WARN]  Dashboard startet ohne Logo.")

LOGO_TAG = (
    f'<img src="data:{LOGO_MIME};base64,{LOGO_B64}" '
    f'alt="Picom Logo" class="logo" />'
    if LOGO_B64 else ""
)

# ---------------------------------------------------------------
# Datenspeicher (Thread-sicher via deque)
# ---------------------------------------------------------------
data_lock  = threading.Lock()
timestamps = deque(maxlen=MAX_POINTS)
wind_vals  = deque(maxlen=MAX_POINTS)
temp_vals  = deque(maxlen=MAX_POINTS)   # Temperatur-Zeitreihe
last_error   = {"msg": None}
current_temp = {"value": None, "error": None}   # °C, Madison

# ---------------------------------------------------------------
# Funktion: Windspeed (m/s) aus TD3 lesen
# ---------------------------------------------------------------
def get_rm_wind() -> float | None:
    """Liest den Windspeed-Wert in m/s (TD3) von der Zielseite."""
    try:
        response = requests.get(URL, auth=(USERNAME, PASSWORD), timeout=5)
        response.raise_for_status()
        soup = BeautifulSoup(response.text, "html.parser")

        for td in soup.find_all("td"):
            # if "RM-Wind" in td.text:
            if "RM-Fiber" in td.text:
                td2 = td.find_next("td")
                # td3 = td2.find_next("td") if td2 else None
                # if td3:
                if td2:
                    # raw = td3.text.strip()
                    raw = td2.text.strip()
                    print(f"[DEBUG] Rohwert: {repr(raw)}")

                    match = re.search(r"[\d]+[.,]?[\d]*", raw)
                    if match:
                        value = float(match.group().replace(",", "."))
                        print(f"[DEBUG] Parsed:  {value} m/s")
                        return value

        last_error["msg"] = "Windspeed-Wert nicht im HTML gefunden."
        return None

    except requests.exceptions.ConnectionError:
        last_error["msg"] = f"Verbindungsfehler zu {URL}"
        return None
    except requests.exceptions.Timeout:
        last_error["msg"] = "Zeitüberschreitung beim Verbindungsaufbau."
        return None
    except requests.exceptions.HTTPError as e:
        last_error["msg"] = f"HTTP-Fehler: {e}"
        return None
    except ValueError:
        last_error["msg"] = "Wert konnte nicht als Zahl gelesen werden."
        return None
    except Exception as e:
        last_error["msg"] = f"Unbekannter Fehler: {e}"
        return None

# ---------------------------------------------------------------
# Funktion: Aktuelle Außentemperatur via wttr.in 
# ---------------------------------------------------------------
WEATHER_URL = "https://wttr.in/Madison,WI?format=j1"

def get_temperature() -> None:
    """Ruft die aktuelle Temperatur für Madison, WI ab (wttr.in)."""
    try:
        r = requests.get(WEATHER_URL, timeout=8,
                         headers={"User-Agent": "rm-wind-dashboard/1.0"})
        r.raise_for_status()
        data = r.json()
        temp_c = float(
            data["current_condition"][0]["temp_C"]
        )
        current_temp["value"] = temp_c
        current_temp["error"] = None
        print(f"[DEBUG] Temperatur Madison: {temp_c} °C")
    except Exception as e:
        current_temp["error"] = str(e)
        print(f"[WARN] Temperatur-Abfrage fehlgeschlagen: {e}")

# ---------------------------------------------------------------
# Hintergrund-Thread: pollt die Webseite regelmäßig
# ---------------------------------------------------------------
def polling_loop():
    temp_counter = 0
    while True:
        wind = get_rm_wind()
        # Temperatur alle 10 Minuten aktualisieren
        if temp_counter % 10 == 0:
            get_temperature()
        temp_counter += 1
        if wind is not None:
            last_error["msg"] = None
            with data_lock:
                timestamps.append(datetime.now().strftime("%H:%M"))
                wind_vals.append(wind)
                # Temperaturwert parallel zur Wind-Zeitreihe speichern
                temp_vals.append(current_temp["value"])
        time.sleep(POLL_INTERVAL)

# ---------------------------------------------------------------
# Flask-App
# ---------------------------------------------------------------
app = Flask(__name__)

HTML_TEMPLATE = """<!DOCTYPE html>
<html lang="de">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0"/>
  <title>Wind und Temperatur Standort: Madison</title>
  <script src="https://cdnjs.cloudflare.com/ajax/libs/Chart.js/4.4.1/chart.umd.min.js"></script>
  <style>
    @import url('https://fonts.googleapis.com/css2?family=Share+Tech+Mono&family=Barlow:wght@300;600&display=swap');

    :root {
    --bg:        #f5f7f9;
    --panel:     #ffffff;
    --border:    #d0d7de;
    --accent:    #007f5f;
    --accent2:   #d00000;
    --text:      #1a1a1a;
    --muted:     #6b7280;
    --grid:      rgba(0,0,0,0.05);
  }

    *, *::before, *::after { box-sizing: border-box; margin: 0; padding: 0; }

    body {
      background: var(--bg);
      color: var(--text);
      font-family: 'Barlow', sans-serif;
      font-weight: 300;
      min-height: 100vh;
      display: flex;
      flex-direction: column;
      align-items: center;
      padding: 2rem 1rem;
      background-image:
        linear-gradient(var(--grid) 1px, transparent 1px),
        linear-gradient(90deg, var(--grid) 1px, transparent 1px);
      background-size: 40px 40px;
    }

    header {
      width: 100%;
      max-width: 1100px;
      display: flex;
      align-items: center;
      gap: 1.2rem;
      margin-bottom: 2.5rem;
      border-bottom: 1px solid var(--border);
      padding-bottom: 1rem;
    }

    /* ── Logo ── */
    header .logo {
      height: 42px;          /* Höhe anpassen falls nötig */
      width: auto;
      object-fit: contain;
      flex-shrink: 0;
    }

    /* Trennstrich zwischen Logo und Titel */
    header .divider {
      width: 1px;
      height: 36px;
      background: var(--border);
      flex-shrink: 0;
    }

    header h1 {
      font-family: 'Share Tech Mono', monospace;
      font-size: 1.5rem;
      color: var(--accent);
      letter-spacing: 0.08em;
      text-transform: uppercase;
    }

    header .sub {
      font-size: 0.8rem;
      color: var(--muted);
      letter-spacing: 0.05em;
      margin-left: auto;     /* nach rechts schieben */
    }

    .cards {
      display: flex;
      gap: 1rem;
      width: 100%;
      max-width: 1100px;
      margin-bottom: 1.5rem;
    }

    .card {
      flex: 1;
      background: var(--panel);
      border: 1px solid var(--border);
      border-radius: 4px;
      padding: 1.2rem 1.5rem;
    }

    .card .label {
      font-size: 0.7rem;
      letter-spacing: 0.12em;
      text-transform: uppercase;
      color: var(--muted);
      margin-bottom: 0.4rem;
    }

    .card .value {
      font-family: 'Share Tech Mono', monospace;
      font-size: 2.4rem;
      color: var(--accent);
      line-height: 1;
    }

    .card .value.error { color: var(--accent2); font-size: 1rem; margin-top: 0.4rem; }
    .card .value.na    { color: var(--muted); }
    #temp-val          { color: #FFD700; }

    .card .unit {
      font-size: 0.85rem;
      color: var(--muted);
      margin-top: 0.2rem;
    }

    .status-dot {
      display: inline-block;
      width: 8px; height: 8px;
      border-radius: 50%;
      background: var(--muted);
      margin-right: 6px;
      transition: background 0.4s;
    }
    .status-dot.ok   { background: var(--accent);  box-shadow: 0 0 6px var(--accent); }
    .status-dot.err  { background: var(--accent2); box-shadow: 0 0 6px var(--accent2); }

    .chart-wrap {
      width: 100%;
      max-width: 1100px;
      background: var(--panel);
      border: 1px solid var(--border);
      border-radius: 4px;
      padding: 1.5rem;
    }

    .chart-title {
      font-size: 0.7rem;
      letter-spacing: 0.12em;
      text-transform: uppercase;
      color: var(--muted);
      margin-bottom: 1rem;
    }

    footer {
      margin-top: 2rem;
      font-size: 0.7rem;
      color: var(--muted);
      letter-spacing: 0.08em;
      font-family: 'Share Tech Mono', monospace;
    }
  </style>
</head>
<body>

  <header>
    {{ LOGO_TAG | safe }}
    {% if LOGO_TAG %}<span class="divider"></span>{% endif %}
    <h1>Wind and Temperature<br><span style="font-size:1rem; letter-spacing:0.06em;">Location: Madison, WI</span></h1>
    <span class="sub">192.168.0.2 &nbsp;·&nbsp; 24h horizon &nbsp;·&nbsp; Refreshed every 60s</span>
  </header>

  <div class="cards">
    <div class="card">
      <div class="label">Current wind speed</div>
      <div class="value na" id="current-val">—</div>
      <div class="unit">m/s</div>
    </div>
    <div class="card">
      <div class="label" style="margin-bottom:0.6rem;">24h Statistik</div>
      <div style="display:flex; gap:1.5rem; align-items:flex-end;">
        <div>
          <div class="label">Maximum</div>
          <div class="value na" id="max-val" style="font-size:1.5rem;">—</div>
          <div class="unit">m/s</div>
        </div>
        <div>
          <div class="label">Average</div>
          <div class="value na" id="avg-val" style="font-size:1.5rem;">—</div>
          <div class="unit">m/s</div>
        </div>
      </div>
    </div>
    <div class="card">
      <div class="label">Temperature</div>
      <div class="value na" id="temp-val">—</div>
      <div class="unit">°C</div>
    </div>
    <div class="card" style="flex:1.8">
      <div class="label">Status</div>
      <div style="display:flex; align-items:center; margin-top:0.6rem;">
        <span class="status-dot" id="status-dot"></span>
        <span id="status-text" style="font-size:0.85rem; color:var(--muted)">Verbinde…</span>
      </div>
      <div class="value error" id="error-msg" style="display:none"></div>
    </div>
  </div>

  <div class="chart-wrap">
    <div class="chart-title">Wind speed &amp; Temperature · previous 24hr (1 dot / min)</div>
    <canvas id="windChart" height="60"></canvas>
  </div>

  <footer id="last-update">Last Update: —</footer>

  <script>
    const ctx = document.getElementById('windChart').getContext('2d');
    const chart = new Chart(ctx, {
      type: 'line',
      data: {
        labels: [],
        datasets: [
          {
            label: 'Wind speed (m/s)',
            data: [],
            borderColor: '#00c853',
            backgroundColor: 'rgba(0,200,83,0.07)',
            borderWidth: 1.8,
            pointRadius: 0,
            pointHoverRadius: 4,
            tension: 0.3,
            fill: true,
            yAxisID: 'yWind',
          },
          {
            label: 'Temperature (°C)',
            data: [],
            borderColor: '#FFD700',
            backgroundColor: 'rgba(255,215,0,0.06)',
            borderWidth: 1.8,
            pointRadius: 0,
            pointHoverRadius: 4,
            tension: 0.3,
            fill: false,
            yAxisID: 'yTemp',
          }
        ]
      },
      options: {
        animation: { duration: 300 },
        interaction: { mode: 'index', intersect: false },
        scales: {
          x: {
            ticks: {
              color: '#4a6065',
              font: { family: 'Share Tech Mono', size: 10 },
              maxRotation: 0,
              callback: function(val, index) {
                return index % 60 === 0 ? this.getLabelForValue(val) : '';
              }
            },
            grid: { color: 'rgba(0,229,200,0.06)' },
          },
          yWind: {
            type: 'linear',
            position: 'left',
            ticks: {
              color: '#00c853',
              font: { family: 'Share Tech Mono', size: 11 },
              callback: v => v.toFixed(1) + ' m/s',
            },
            grid: { color: 'rgba(0,229,200,0.06)' },
            beginAtZero: true,
            title: {
              display: true,
              text: 'Wind (m/s)',
              color: '#00c853',
              font: { family: 'Share Tech Mono', size: 11 },
            }
          },
          yTemp: {
            type: 'linear',
            position: 'right',
            ticks: {
              color: '#FFD700',
              font: { family: 'Share Tech Mono', size: 11 },
              callback: v => v.toFixed(1) + ' °C',
            },
            grid: { drawOnChartArea: false },
            title: {
              display: true,
              text: 'Temperature (°C)',
              color: '#FFD700',
              font: { family: 'Share Tech Mono', size: 11 },
            }
          }
        },
        plugins: {
          legend: {
            display: true,
            labels: {
              color: '#c8d8da',
              font: { family: 'Share Tech Mono', size: 11 },
              boxWidth: 14,
            }
          },
          tooltip: {
            backgroundColor: '#111618',
            borderColor: '#1e2d2f',
            borderWidth: 1,
            titleColor: '#00e5c8',
            bodyColor: '#c8d8da',
            titleFont: { family: 'Share Tech Mono' },
          }
        }
      }
    });

    async function fetchData() {
      try {
        const res  = await fetch('/api/data');
        const json = await res.json();

        chart.data.labels            = json.timestamps;
        chart.data.datasets[0].data  = json.values;
        chart.data.datasets[1].data  = json.temp_values;
        chart.update();

        const vals = json.values;
        if (vals.length > 0) {
          const cur = vals[vals.length - 1];
          const max = Math.max(...vals);
          const avg = vals.reduce((a, b) => a + b, 0) / vals.length;
          document.getElementById('current-val').textContent = cur.toFixed(1);
          document.getElementById('max-val').textContent     = max.toFixed(1);
          document.getElementById('avg-val').textContent     = avg.toFixed(1);
          ['current-val','max-val','avg-val'].forEach(id => {
            document.getElementById(id).classList.remove('na');
          });
        }

        // Temperatur
        const tempEl = document.getElementById('temp-val');
        if (json.temperature !== null && json.temperature !== undefined) {
          tempEl.textContent = json.temperature.toFixed(1);
          tempEl.classList.remove('na');
        } else {
          tempEl.textContent = json.temp_error ? 'Fehler' : '—';
          tempEl.classList.add('na');
        }

        const dot   = document.getElementById('status-dot');
        const txt   = document.getElementById('status-text');
        const errEl = document.getElementById('error-msg');
        if (json.error) {
          dot.className       = 'status-dot err';
          txt.textContent     = 'Error';
          errEl.style.display = '';
          errEl.textContent   = json.error;
        } else {
          dot.className       = 'status-dot ok';
          txt.textContent     = 'Connected · next query in 60s';
          errEl.style.display = 'none';
        }

        document.getElementById('last-update').textContent =
          'Letztes Update: ' + new Date().toLocaleTimeString('de-DE');

      } catch(e) {
        document.getElementById('status-dot').className = 'status-dot err';
        document.getElementById('status-text').textContent = 'Dashboard-Fehler: ' + e.message;
      }
    }

    fetchData();
    setInterval(fetchData, 60000);
  </script>
</body>
</html>
"""

@app.route("/")
def index():
    return render_template_string(HTML_TEMPLATE, LOGO_TAG=LOGO_TAG)

@app.route("/api/data")
def api_data():
    with data_lock:
        return jsonify({
            "timestamps":   list(timestamps),
            "values":       list(wind_vals),
            "temp_values":  list(temp_vals),
            "error":        last_error["msg"],
            "temperature":  current_temp["value"],
            "temp_error":   current_temp["error"],
        })

# ---------------------------------------------------------------
# Start
# ---------------------------------------------------------------
if __name__ == "__main__":
    get_temperature()          # einmalig sofort beim Start laden
    t = threading.Thread(target=polling_loop, daemon=True)
    t.start()

    print("=" * 50)
    print("  RM-Wind Dashboard – 24h Verlauf")
    print("  → http://localhost:5000")
    print("  Abfrage alle 60 Sekunden")
    print("  Strg+C zum Beenden")
    print("=" * 50)

    app.run(host="0.0.0.0", port=5000, debug=False)
