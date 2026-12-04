# DataPilot AI – Intelligent Data Analytics Platform

DataPilot AI is a web-based analytics platform with authenticated CSV/Excel dataset management, data cleaning, exploratory analysis, saved interactive visualizations, a dataset-aware AI assistant, and downloadable PDF and Excel reports. Django provides the user-facing application and authentication; FastAPI provides isolated data-processing and analytics endpoints.

## Requirements

- Python 3.12
- Windows PowerShell (commands below use the Windows Python launcher)

Groq is used only for the AI Data Assistant. A Groq API key is optional for the rest of the platform and must be configured locally to enable AI responses.

## Setup

From the project directory:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
Copy-Item .env.example .env
python manage.py migrate
```

For local development, the absolute project-root `.env` is loaded with precedence over inherited environment variables, so stale or empty exported values cannot mask local settings. Set `DATAPILOT_ENV=production` in the process environment (or production `.env`) to preserve the production process environment; production variables then take precedence. The `.env` file can configure the Django secret key, debug mode, allowed hosts, FastAPI URL, and Groq model/API key. Keep real credentials only in this ignored local file.

The upload limit defaults to 25 MiB and can be changed with `DATASET_MAX_UPLOAD_SIZE` (bytes) in `.env`.

## Run the services

Open two terminals in the project directory and activate the environment in each:

```powershell
.\.venv\Scripts\Activate.ps1
```

Terminal 1 — Django:

```powershell
python manage.py runserver 8000
```

Terminal 2 — FastAPI:

```powershell
python -m uvicorn services.analytics_api.main:app --port 8001 --reload
```

Visit the welcome page at <http://127.0.0.1:8000>, register or sign in at <http://127.0.0.1:8000/accounts/register/> and <http://127.0.0.1:8000/accounts/login/>, and open the private dashboard at <http://127.0.0.1:8000/dashboard/>. The FastAPI health endpoint is <http://127.0.0.1:8001/health> and its interactive docs are at <http://127.0.0.1:8001/docs>. Start FastAPI to see its connected status in the Django UI.

## Authentication and dashboard

Registration uses Django's built-in user model and password validators. Users can sign in with their username or email address. Dashboard routes require a session-authenticated user; logout is a CSRF-protected POST form. Dataset, analysis, and report records are associated with their owner, and dashboard queries are restricted to the current user.

## Dataset upload and management

The **My Datasets** page lets authenticated users upload CSV (`.csv`) and Excel (`.xlsx`) files, add a name and optional description, select a worksheet when a workbook has multiple sheets, and view a preview of up to 10 rows. CSV validation supports common encodings and detects common delimiters. Excel workbooks are opened in read-only, cached-value mode; spreadsheet formulas are not evaluated.

Files are validated for extension, content, size, and non-empty tabular data before being saved. Uploaded files remain private to their owner through the Django routes. Dataset list, detail, and deletion views are owner-scoped. The configured default size limit is 25 MiB; change `DATASET_MAX_UPLOAD_SIZE` in `.env` to customize it.

## Data cleaning

The authenticated **Data Cleaning** page assesses each selected dataset through the internal FastAPI service. It reports actual missing values, exact duplicate rows, fully empty rows and columns, whitespace and category variants, likely type conversions, IQR outliers, and completeness. Automatic recommendations create a reviewable plan; they do not impute values or remove outliers. Users can add manual operations, preview before/after metrics and rows, then explicitly apply changes.

Applying a plan stores a separate cleaned CSV and its operation/quality summary. The uploaded original is not overwritten. Cleaned downloads and workspace actions are owner-scoped; explicitly deleting the original dataset also removes its derived cleaned files.

The internal processing endpoints are `POST /internal/v1/quality`, `/recommendations`, `/preview`, and `/apply`. They accept uploaded file bytes rather than filesystem paths and require the `X-DataPilot-Internal-Token` header. Django sets this header for server-to-server requests. Configure `FASTAPI_INTERNAL_TOKEN` in `.env` to use a dedicated random token, especially outside local development; when omitted, it falls back to Django's `SECRET_KEY`. The existing `/health` endpoint remains public.

## Exploratory data analysis

The authenticated **Exploratory Analysis** workspace is limited to the current user's datasets. It can analyze the original upload or a saved cleaned version (defaulting to the latest cleaned version) and displays the selected version explicitly. It provides dataset overview metrics, descriptive statistics, categorical distributions, selectable Pearson/Spearman correlations, group-by summaries, IQR/Z-score outlier review, time-series aggregation, statistical observations, and analysis history. Analyses do not modify source datasets; any potential outliers are informational only.

Django resolves and reads the owner-authorized file, sends its bytes to FastAPI, and saves each run and its version label in the existing `AnalysisResult` record. No new database migration is required. The protected EDA endpoints are `POST /internal/v1/eda/overview`, `/full`, `/descriptive`, `/categorical`, `/correlation`, `/group-by`, `/outliers`, and `/time-series`. They use the internal token described above and accept file content rather than arbitrary local paths. Identifier-like columns are omitted from default correlations and automatic insights, with an explicit option to include them. Statistical results are rule-based; no external LLM service is called.

## Interactive visualizations

The authenticated **Visualizations** workspace accepts only datasets owned by the current user and can use the original upload or any saved cleaned version. It supports vertical/horizontal bars, lines, pie/donut, scatter, histogram, box, area, and correlation heatmaps. Configuration includes compatible axes, optional color grouping, category/numeric/date filters, aggregations, sorting, and Top N limits. It shows when filters, aggregation, Top N, or sampling affect a chart. Rule-based recommendations omit likely identifiers.

Charts are rendered interactively with Plotly, with hover, zoom/pan, reset, legend controls, responsive sizing, expand-to-fullscreen, and PNG download. Saved charts retain their owner, dataset, exact version, chart type, settings, filters, and aggregation parameters. Owners can reopen/regenerate, edit, rename, and delete their saved visualizations. Recent saved charts appear on the dashboard; chart creation does not change analysis or report counts.

The internal endpoints are `POST /internal/v1/visualizations/recommendations`, `/prepare`, `/filter`, `/aggregate`, and `/generate`. They share the internal service token and transfer uploaded bytes only; no local paths or user-supplied code are accepted. Saved charts use the new `analytics.SavedVisualization` model, created by the Phase 6 migration. Apply it with `python manage.py migrate`.

## Generative AI data assistant

The authenticated **AI Data Assistant** keeps conversations scoped to the current user, dataset, and exact original or cleaned version. Users can create, rename, clear, delete, and reopen conversations. Messages and calculated observations are stored in the additive `AssistantConversation` and `AssistantMessage` models; source datasets and cleaning history are not changed.

Configure `GROQ_API_KEY` in the local `.env` file to enable responses. `GROQ_MODEL` defaults to `openai/gpt-oss-20b`; change it if that model is unavailable to the configured Groq account. The assistant uses a bounded number of validated tools backed by the existing Pandas EDA and cleaning functions for overview, column information, data quality, statistics, categorical distributions, group-by, correlations, outlier summaries, time series, and chart/cleaning recommendations. It does not execute generated code or accept file paths. Likely identifier columns are excluded by default, outlier tools do not return row contents, and tool outputs are size-limited.

The UI separates calculated dataset observations from AI-generated explanations and suggestions. Prompts, selected-version schema metadata, conversation context, and requested aggregate tool results are sent to Groq; raw dataset rows are not sent. Groq keys are read only by FastAPI, are never included in browser code or diagnostic logs, and `.env` is excluded by `.gitignore`. The protected `GET /internal/v1/assistant/status` endpoint reports only whether a key is configured and the selected model; it does not expose credentials or make a Groq request. If the key is not configured, the assistant remains visible and reports setup instructions without making an external request. The protected `POST /internal/v1/assistant/chat` endpoint uses the existing internal service token and file-byte upload mechanism.

## Automated reports

The authenticated **Reports** workspace generates and previews owner-scoped PDF and Excel workbook (`.xlsx`) reports for a selected original or cleaned dataset version. It supports overview, data quality, exploratory analysis, visualization, AI insight, comprehensive, and custom reports. Users can include completed analyses, saved charts, and saved assistant conversations only when they belong to the selected dataset version. Report history and downloads are private to the report owner; owners can rename, regenerate, and delete their reports.

PDFs use ReportLab and include measured dataset summaries, quality metrics, supported statistical results, saved chart renderings, optional AI responses, recommendations, limitations, and page-numbered footers. Excel workbooks use Pandas and OpenPyXL, with section-specific worksheets, formatted numeric cells, formula-injection protection, and embedded charts for supported saved visualizations. Missing analysis or unsupported time-series inputs are identified rather than filled with invented values. Django resolves the authorized dataset file and requests verified calculations from the internal `POST /internal/v1/reports/data` FastAPI endpoint using the existing internal token and file-byte upload mechanism. Report records and metadata are added through the `reports` app migration; existing report rows are preserved.

## Settings and preferences

The authenticated **Settings** workspace allows users to update their permitted profile fields, change their password through Django's password validators, and persist per-user defaults for dataset version, report format, chart type, date formatting, and number formatting. These defaults are applied only when the user has not explicitly selected a value for the current operation. Settings also shows account-owned resource counts, measurable uploaded/cleaned dataset file sizes, the configured AI model and connection availability, and application details. The sidebar profile popover supports a JPG, JPEG, PNG, or WebP profile photo (up to 5 MiB), with preview, replacement, and removal; photos are stored in private media storage and served only to the authenticated owner. The optional AI connection test is a user-triggered, bounded request; the status display itself does not contact Groq. Server credentials are not editable or displayed in the user interface.

## Architecture

```mermaid
flowchart LR
    Browser[Browser: HTML, CSS, JavaScript, Plotly] -->|Session-authenticated pages and forms| Django[Django: accounts, dashboard, datasets, reports]
    Django -->|SQLite ORM| DB[(SQLite: local development)]
    Django -->|Owner-authorized file bytes + internal token| API[FastAPI: validation, cleaning, EDA, charts, report data]
    Django -->|Private files| Media[(Local private media storage)]
    API -->|Aggregate-only AI context when requested| Groq[Groq API: optional assistant responses]
    API -->|Validated calculations and chart data| Django
    Django -->|Rendered pages and protected downloads| Browser
```

The dataset workflow is: authenticated upload and validation → private original file → optional cleaned versions → version-specific analysis, charts, assistant conversations, and reports. Django authorizes and reads the selected file before sending its bytes to FastAPI; the analytics service does not receive arbitrary filesystem paths. AI requests use bounded, validated analytical tools and aggregate results rather than raw dataset rows.

## Security, privacy, and known limitations

- Keep `.env` and all production secrets outside source control. `.env.example` contains placeholders only.
- Dataset uploads, cleaned versions, profile photos, and generated reports live under private media storage and should not be served as public static files. Downloads and profile-photo reads go through authenticated, owner-scoped Django views.
- The internal FastAPI endpoints require the shared `FASTAPI_INTERNAL_TOKEN`; keep FastAPI on a private interface/network and use a strong dedicated token outside local development. `/health` is intentionally public and reveals service availability only.
- Django forms use CSRF protection for state-changing requests, and private application views use session authentication and owner-scoped queries. Automated checks reduce risk but do not constitute a complete security guarantee.
- Data quality measurements describe observable properties such as missingness, duplicate rows, and statistical outlier candidates; completeness alone does not establish accuracy, validity, consistency, or machine-learning suitability.
- Local development uses SQLite and filesystem media storage. A multi-user production deployment should evaluate PostgreSQL and private object storage. Very large uploads and expensive analyses remain bounded by configured resource limits.
- AI features require an optional Groq API key and depend on the configured model and provider availability. Without a key, the rest of the analytics application remains usable.

## Deployment preparation (not deployed)

For a production environment, set `DATAPILOT_ENV=production`, `DJANGO_DEBUG=False`, a unique high-entropy `DJANGO_SECRET_KEY`, and explicit `DJANGO_ALLOWED_HOSTS`. Configure a dedicated `FASTAPI_INTERNAL_TOKEN`, the internal FastAPI URL, and (if AI is enabled) `GROQ_API_KEY` through the deployment platform's secret manager. Never reuse the example development secret or expose the FastAPI internal port publicly. Use HTTPS at the reverse proxy/load balancer and configure secure cookies, trusted proxy headers, and redirect behavior to match that infrastructure.

Run Django's `collectstatic` during release and serve collected static files through the chosen web server or static-file service. Keep uploads and generated reports in access-controlled private storage; do not expose `MEDIA_ROOT` as a public static directory. Run Django and FastAPI as separate managed processes with restart policies and health monitoring. Back up the database and private media together, test restore procedures, and apply only additive, reviewed migrations as part of a release. SQLite is retained for local development; evaluate PostgreSQL before a concurrent multi-user deployment. No deployment, hosting, or public publishing is configured by this project. Django's deployment check still reports that HSTS subdomain inclusion and browser preload are unset; enable those only after confirming the domain and all subdomains are HTTPS-only and the owner intends preload submission.

## Tests and checks

Run the application tests and verify migration state with:

```powershell
python manage.py test
python manage.py makemigrations --check --dry-run
python manage.py migrate --check
python manage.py check
```

## Project layout

```text
datapilot_ai/
├── accounts/                 # Registration, login, and logout
├── analytics/                # Analyses, saved visualizations, and assistant conversations
├── config/                   # Django settings and URL/ASGI/WSGI config
├── dashboard/                # Dashboard, EDA, visualization, cleaning, and assistant workspaces
├── datasets/                 # Upload, validation, preview, and management
├── media/                    # Local uploads (excluded from Git)
├── reports/                  # Owner-scoped PDF/XLSX report generation and downloads
├── services/
│   └── analytics_api/         # FastAPI cleaning, EDA, charts, reports, and Groq assistant tools
├── static/                    # CSS and JavaScript
├── templates/                 # Authentication, dashboard, and dataset pages
├── .env.example
├── manage.py
└── requirements.txt
```

## Local data and secrets

The `.gitignore` excludes virtual environments, environment files other than `.env.example`, SQLite/database files, logs, temporary files, collected static files, and everything under local `media/` except its placeholder file. Keep real credentials in `.env`, never in source control.
