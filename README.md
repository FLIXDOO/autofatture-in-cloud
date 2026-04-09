# Autofatture

App desktop (macOS) per generare automaticamente **autofatture italiane** (TD17/TD18/TD19) a partire da fatture PDF di fornitori esteri, e caricarle su **Fatture in Cloud**.

![Python](https://img.shields.io/badge/Python-3.11+-blue) ![Flask](https://img.shields.io/badge/Flask-Web_Backend-lightgrey) ![Gemini](https://img.shields.io/badge/Gemini_AI-2.5_Pro-orange) ![macOS](https://img.shields.io/badge/macOS-Desktop_App-black)

## Come funziona

1. **Trascina** una o piu fatture PDF nella finestra
2. **Gemini AI** estrae i dati e genera il JSON dell'autofattura, applicando IVA 22% e conversione valuta automatica (via Banca d'Italia)
3. L'autofattura viene **creata su Fatture in Cloud** con il PDF originale come allegato
4. Nella sezione **Riepilogo** puoi consultare lo storico per mese, con totali e link diretti a FiC
5. **Scarica ZIP** con tutte le autofatture PDF (generate da FiC) e i relativi allegati originali

## Funzionalita

- **Drag & drop** multiplo con coda di elaborazione sequenziale
- **Log in tempo reale** per ogni fattura (estrazione, chiamate AI, tool calls, upload FiC)
- **cURL copiabili** con autenticazione per ogni fattura creata (GET, PUT, DELETE)
- **Riepilogo mensile** con tabella riassuntiva, totali netti/IVA/lordi
- **Download ZIP** con progress SSE e dialogo nativo di salvataggio
- **Impostazioni** configurabili da UI:
  - API Keys (Gemini, Fatture in Cloud)
  - Modello AI (default: `gemini-2.5-pro`, configurabile)
  - Prompt di sistema personalizzabile
- Configurazione salvata in `~/Library/Application Support/Autofatture/config.json`

## Requisiti

- **macOS** (testato su macOS 15 / Apple Silicon)
- **Python 3.11+**
- API Key [Google Gemini](https://aistudio.google.com/app/apikey)
- API Key + Account ID [Fatture in Cloud](https://developers.fattureincloud.it/)

## Setup

```bash
# Clona il repo
git clone https://github.com/flixdoo/autofatture-web.git
cd autofatture-web

# Crea virtual environment
python3 -m venv venv
source venv/bin/activate

# Installa dipendenze
pip install -r requirements.txt

# Fix per py2app (opzionale, solo se il build fallisce)
pip install --force-reinstall --no-binary charset_normalizer charset_normalizer
```

## Utilizzo

### Come web app (sviluppo)

```bash
source venv/bin/activate
python app.py
# Apri http://localhost:5000
```

### Come app desktop

```bash
# Build
./build.sh

# L'app si trova in dist/Autofatture.app
open dist/Autofatture.app
```

Al primo avvio l'app chiede di configurare le API key. Successivamente le impostazioni sono accessibili tramite l'icona ingranaggio.

## Struttura

```
autofatture-web/
├── app.py              # Backend Flask (routes, AI, FiC API, ZIP builder)
├── config.py           # Gestione config in Application Support
├── run.py              # Launcher PyWebView (desktop wrapper)
├── prompt.md           # Prompt di sistema per Gemini (default)
├── templates/
│   └── index.html      # Frontend single-page (UI + JS)
├── setup.py            # Configurazione py2app
├── build.sh            # Script di build
├── requirements.txt    # Dipendenze Python
└── Autofatture.icns    # Icona app
```

## Normativa

L'app genera autofatture conformi agli standard SDI per la fatturazione elettronica italiana:

| Tipo Documento | Descrizione |
|---|---|
| **TD17** | Acquisto servizi da soggetto estero |
| **TD18** | Acquisto beni intracomunitari (UE) |
| **TD19** | Acquisto beni extra-UE (art. 17 c.2 DPR 633/72) |

La conversione valuta utilizza i tassi di cambio ufficiali della **Banca d'Italia**.

## Tech Stack

- **Backend:** Flask (Python)
- **AI:** Google Gemini via OpenAI-compatible SDK (con tool calling per conversione valuta)
- **API:** Fatture in Cloud v2
- **Desktop:** PyWebView + py2app
- **PDF Parsing:** pdfplumber

## License

Private — Flixdoo
