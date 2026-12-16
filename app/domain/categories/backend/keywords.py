# Backend Development category — tiered classifier vocabulary
#
# Core keywords are strong standalone evidence; supporting keywords require
# aggregation. NOISE_KEYWORDS are excluded from scoring entirely.

# Positive evidence: Backend Development / APIs / Databases / Server-side.
POSITIVE_KEYWORDS = {

    "frameworks": {
        "core": {
            "laravel": 9,
            # Arabic spelling of Laravel (2026-10-22 run 13 fn_deterministic
            # recovery, rowid 20393/20395 'إضافة أزرار تفاعلية لرسائل واتس آب
            # المرتبطة بنظام حجوزات لارافيل' -- a Laravel + WhatsApp webhook
            # + booking-database build). The English 'laravel' core could not
            # match the Arabic spelling, so the profile saw no framework
            # signal at all and the job died at insufficient_signal.
            # Normalisation folds the Arabic letters but does not transliterate,
            # so the Arabic form needs its own entry.
            # Production phrase count: 1 title / 18 bodies (all Arabic Laravel
            # gigs) -- see the run-13 probe for the accepted-job collateral.
            "لارافيل": 8,
            "php": 7,
            "django": 8,
            "flask": 7,
            "fastapi": 8,
            "spring boot": 9,
            "spring": 8,
            "asp.net": 8,
            "nodejs": 8,
            "node.js": 8,
            "nestjs": 8,
            "ruby on rails": 8,
            "ruby": 6,
            "golang": 6,
            "rust": 6,
            "java": 6,
            # 2026-10-08 run-4 audit: 11563 'Medior Full Stack JS Developer'
            # (Node/JS API + web app + code-review engagement).
            "full stack js": 7,
            # 2026-10-08 run-4 audit: rowids 11221 '.Net Developer' and
            # 11524 '.NET Technical Lead' kept missing backend — '.net'
            # sits only in supporting w4 (".net" surface ".Net Developer"
            # today). .NET 6/8, EF, Blazor are backend stacks.
            "net developer": 8,
            # 2026-10-08 run-4 audit (missed .NET titles): 'Full Stack .NET
            # Technical Lead' (11524), '.Net Developer' (11221) and 'Medior
            # Full Stack JS Developer' often includes .NET/JS backend.
            ".net technical lead": 8,
            ".net developer": 8,
        },
        "supporting": {
            "express": 3,
            "go": 3,
            "c#": 3,
            ".net": 4,
            "python": 3,
            "microservice": 4,
            "microservices": 4,
            "serverless": 4,
            "lambda": 4,
            "cloud function": 4,
        },
    },

    "databases": {
        "core": {
            "postgresql": 8,
            "postgres": 8,
            "mysql": 8,
            "mongodb": 8,
            "redis": 7,
            "elasticsearch": 7,
            "sqlite": 6,
            "oracle": 7,
            "sql server": 7,
            "dynamodb": 7,
            "cassandra": 7,
            "neo4j": 7,
            "firebase": 6,
            "supabase": 6,
            # Database-engineering collocation (2026-08-24 audit): 13
            # corpus hits, predominantly genuine DB builds (445, 4029, 6612
            # accepted; 8148 trucking web-database missed).
            "database development": 7,
            "profile fields": 7,
            "user profile fields": 7,
        },
        "supporting": {
            "database design": 4,
            "database schema": 4,
            "migration": 3,
            "seed": 3,
            "orm": 3,
            "prisma": 4,
            "sequelize": 4,
            "typeorm": 4,
            "sqlalchemy": 4,
            "mongoose": 4,
        },
    },

    "api": {
        "core": {
            "rest api": 9,
            "restful": 8,
            "restful api": 9,
            "graphql": 8,
            "grpc": 7,
            "api development": 8,
            "api design": 8,
            "api integration": 7,
            "web api": 7,
            "web service": 7,
            "microservice": 7,
            "microservices": 7,
            "soap": 6,
            "websocket": 7,
            "socket.io": 7,
            "بناء api": 8,
            # Payment gateway integrations (2026-08-26 audit): voucher/redemption
            # API job (40671815) lacked payment-gateway-specific vocabulary.
            "stripe": 8,
            "razorpay": 8,
            "paypal": 7,
            # Integration/automation-workflow engineering (plural forms +
            # webhook/automation-tooling tokens so API-integration and
            # workflow-automation gigs claim backend instead of defaulting
            # to frontend or being suppressed). 2026-09-02 run 31:
            # 12576 (Shopify<->Camex sync via Make/Integromat + webhooks)
            # wrongly routed to frontend; 12588 (API integrations &
            # automation workflows) Gemini-picked frontend though its
            # tracks are backend/AI-agent integration work.
            "api integrations": 8,
            "rest apis": 8,
            # NOTE: 'webhook'/'webhooks'/'integration developer' are
            # intentionally NOT added here (2026-09-02 run 31 collateral):
            # they are too broad and fire on AI-agent, CRM, and trading
            # jobs, pushing clean ai_ml jobs (12434/12768) into spurious
            # arbitration and pulling previously-rejected CRM/trading jobs
            # (12274/12425) into consideration. Only specific integration
            # engineering tokens stay core so 12576 (via integromat/rest
            # apis) and 12588 (via api integrations/workflow automation)
            # claim backend without broad collateral.
            "workflow automation": 7,
            "workflow automations": 7,
            "automation workflow": 7,
            "automation workflows": 7,
            "integromat": 7,
        },
        "supporting": {
            "endpoint": 3,
            "endpoints": 3,
            "route": 2,
            "routes": 2,
            "controller": 3,
            "middleware": 3,
            "swagger": 4,
            "openapi": 4,
            "postman": 3,
            # Goal A lone-core supporting (2026-09-24 Goal-A audit):
            # delivery-identical reroutes that were lone-core needs_gemini
            # (< 5 supporting) despite wholly-backend deliverables. Each
            # phrase is word-boundary exclusive to its target across the
            # window and DB-accepted populations; zero delivery collateral.
            "vote counts": 2,                  # 4950 influencer voting (supp seed 3 -> 5)
            "at the money options": 5,         # 5289 TradingView ATM options
        },
    },

    "architecture": {
        "core": {
            "backend": 8,
            "back-end": 8,
            "server side": 7,
            "server-side": 7,
            "serverless": 7,
            "hexagonal architecture": 7,
            "domain driven design": 7,
            "ddd": 6,
            "cqrs": 7,
            "event sourcing": 7,
            "message queue": 6,
            "rabbitmq": 7,
            "kafka": 7,
            "redis queue": 6,
            # ERP/CRM platforms (2026-08-26 audit): "ربط نظام Odoo" was
            # rejected with no matching keywords — genuine backend integration.
            "odoo": 8,
            "zoho": 7,
            "salesforce": 7,
            # Arabic backend-integration collocations.
            "ربط نظام": 8,
            "ربط مشروع": 7,
            # ERPNext/Frappe ERP platforms — custom builds & customization.
            "erpnext": 8,
            "frappe": 8,
            "فرابي": 8,
        },
        "supporting": {
            "clean architecture": 3,
            "repository pattern": 4,
            "service layer": 4,
            "dependency injection": 4,
            "inversion of control": 4,
        },
    },

    "auth_security": {
        "core": {
            "authentication": 7,
            "authorization": 7,
            "oauth": 7,
            "oauth2": 7,
            "jwt": 7,
            "session management": 6,
            "rbac": 7,
            "role-based access": 7,
            "access control": 6,
            "encryption": 5,
            "hashing": 4,
            "bcrypt": 5,
            "performance and security audit": 8,
            "security scan": 7,
        },
        "supporting": {
            "ssl": 3,
            "tls": 3,
            "login": 3,
            "signup": 3,
            "registration": 3,
            "password reset": 3,
            "two factor": 3,
            "2fa": 3,
            "mfa": 3,
        },
    },

    "devops_backend": {
        "core": {
            "docker": 7,
            "دوكر": 7,
            "vps": 7,
            "kubernetes": 7,
            "nginx": 6,
            "apache": 6,
            "linux server": 6,
            "ci/cd": 6,
            "jenkins": 6,
            "github actions": 6,
            "gitlab ci": 6,
            "heroku": 5,
            "digitalocean": 5,
            "linode": 5,
            "vultr": 5,
            "devops": 7,
            "dev ops": 7,
        },
        "supporting": {
            "aws": 3,
            "gcp": 3,
            "azure": 3,
            "deployment": 3,
            "scaling": 3,
            "load balancer": 3,
            "reverse proxy": 3,
            "cors": 3,
            "rate limiting": 3,
            "caching": 3,
            "cdn": 3,
        },
    },

    "healthcare": {
        "core": {
            "hl7": 8,
            "mirth": 7,
            "fhir": 7,
        },
        "supporting": {},
    },

    # Arabic web-platform build family (2026-08-30 run 24). CORE here (and
    # in frontend) so a generic 'منصة تعليمية' build produces two direct
    # matches -> needs_gemini -> LLM lands it on full_stack/backend/frontend
    # instead of a silent reject (mostaql:1272797 + 30 corpus siblings).
    # Variants: 'ت' typo; V ل-prefixed forms (لمنصة تعليمية) break \b after
    # normalize (ل attaches to منصة), so they need their own entries.
    "web_platforms": {
        "core": {
            "منصة تعليمية": 7,
            "منصت تعليمية": 7,
            "لمنصة تعليمية": 7,
            "لمنصت تعليمية": 7,
            # Generic Arabic web-platform build (2026-09-03 run 32). Mirrors
            # frontend 'منصة ويب' so a generic platform build produces two
            # direct matches -> needs_gemini -> full_stack (12804 subscriptions
            # platform, 13035 travel-planning platform). Concrete 'منصة ويب'
            # phrase only, not bare منصة (collateral).
            "منصة ويب": 7,
            "منصت ويب": 7,
            # Arabic 'electronic platform' (2026-09-13 run 2): mirrors
            # frontend منصة إلكترونية so rowid 19145 'بناء منصة إلكترونية
            # خاصة لمكتب تصميم داخلي' (services + portfolio + contract
            # e-signing + payments) produces two direct matches ->
            # needs_gemini -> full_stack arbitration (was ZERO coverage ->
            # silent reject).
            "منصة إلكترونية": 7,
            "منصه الكترونيه": 7,
            "منصة الكترونية": 7,
            # Arabic 'web app' (2026-09-13 run 1): mirrors frontend تطبيق ويب
            # so sibling pair 18596/18600 'تطبيق ويب لإدارة الاشتراكات
            # الشهرية لمطعم' produces two direct matches -> needs_gemini ->
            # full_stack instead of a lone frontend notify.
            "تطبيق ويب": 6,
            # Arabic website login/auth bug-fix (2026-09-13 run 2): rowid
            # 19093/19096 'صيانة على موقع الإلكتروني السابق' (Jazaline site:
            # employee login data reported wrong) rejected insufficient_signal
            # -- the described problem is a functional login/auth bug fix in
            # an existing site, NOT an employment/ops task despite the صيانة
            # (maintenance) framing. Backend login-auth routing: mirrors
            # frontend so a web 'login issue' job produces a match here.
            "صيانة على موقع": 6,
            "بيانات الدخول": 6,
            "مشكلة في الدخول": 6,
            # Arabic 'meetings site' (2026-09-13 run 1): mirrors frontend
            # موقع اجتماعات so 18918/18922 (event/meetings platform builds)
            # produce ambiguity -> full_stack arbitration (was ZERO coverage
            # -> silent reject).
            "موقع اجتماعات": 7,
            "replit": 7,
            "replit project": 7,
        },
        "supporting": {},
    },

    # Payment-gateway integration builds (2026-09-13 run 1). 18720/18725
    # 'ربط بوابة دفع وتفعيل الضمان لمنصة وساطة' (escrow-platform payment
    # gateway wiring) had zero vocabulary -> insufficient_signal reject.
    # Also lifts 18638/18640 'لوحة تحكم SaaS' store builds to arbitration:
    # 'تكامل بوابة دفع' body hit + saas core negative -> needs_gemini.
    # 'بوابة دفع'/'ربط بوابة' are surgical payment-integration phrases;
    # title hits route directly to backend. ('متجر إلكتروني' deliberately
    # NOT a backend core: sales-log cleanup gigs 18736/18740/18777/18779
    # 'تنظيف سجل مبيعات ضخم لمتجر إلكتروني' would title-notify wrongly.)
    "payment_gateways": {
        "core": {
            "بوابة دفع": 7,
            "ربط بوابة": 8,
            "payment processing": 8,
            "payment automation": 8,
            "mobile money": 7,
            "wallet integration": 7,
        },
        "supporting": {},
    },

    # Company-registry/API integration builds (2026-09-13 run 1). 18702
    # 'UK Companies House Integration Specialist' (filing/company-data API
    # integration) had only supporting python/.net (sum 7 < 12) -> reject.
    # Narrow UK-specific phrase, low collision risk.
    "company_registry": {
        "core": {
            "companies house": 7,
        },
        "supporting": {},
    },

    # Medical-imaging system builds (2026-10-20 run 12): rowid 19678
    # 'Sistema PACS y DICOM para Radiología' (PACS/radiology system
    # intercommunicating equipment-patient, full DICOM tooling) rejected
    # No-Matching-Keywords -- backend had ZERO medical-imaging vocabulary.
    # DICOM/PACS are unambiguous server-side imaging-system cores. Window
    # word-boundary screen: 'dicom'/'pacs' each hit exactly 1 job (19678
    # itself), no accepted collateral.
    "medical_imaging": {
        "core": {
            "dicom": 8,
            "pacs": 8,
        },
        "supporting": {},
    },

    # Point-of-sale system builds (2026-10-20 run 12): rowid 19801
    # 'Develop Grocery POS System' (inventory/barcode/reports/loyalty)
    # rejected insufficient_signal. 'pos' alone is NOISE-broad, so only the
    # explicit system-collocations are cores. 'pos system' hits exactly 1
    # window job (19801, via 'point-of-sale' normalized); no accepted
    # collateral. 'point of sale' kept for the hyphenated/expanded writing.
    "pos_systems": {
        "core": {
            "point of sale": 7,
            "pos system": 7,
        },
        "supporting": {},
    },

    # IoT/energy-flow automation builds (2026-10-20 run 12): rowid 19713
    # 'Victron PV Automation with Node-RED' rejected core_negative_no_core
    # (the data_analysis 'energyplus'-adjacent negative fired). Node-RED
    # flow engineering is backend integration work. 'node-red' hits exactly
    # 1 window job (19713); no accepted collateral.
    "iot_automation": {
        "core": {
            "node-red": 7,
            "node red": 7,
        },
        "supporting": {},
    },

    # Arabic Chrome-extension / browser-extension builds (2026-10-20 run 12):
    # rowid 19514/19520 'برمجة إضافة كروم للتنقل التلقائي ... مع نظام اشتراك
    # وتفعيل' (Chrome extension + licence-code server + admin panel,
    # cross-posted on مستقل/Mostaql) rejected insufficient_signal. Mirrored
    # CORE here (and the browser-extension family lives in data_analysis
    # NEGATIVE), so the build reaches arbitration instead of a silent reject.
    # 'إضافة كروم' hits exactly 2 window jobs (19514/19520); 'إضافات كروم'
    # hits 1 (19514). No accepted collateral.
    "browser_extension_build": {
        "core": {
            "إضافة كروم": 7,
            "إضافات كروم": 7,
        },
        "supporting": {},
    },

    # Email-infrastructure/automation builds. Build vocabulary only:
    # pure tool-onboarding / cold-email-service gigs reach arbitration
    # (lone 'email deliverability' < supporting minimum) and reject.
    "email_infrastructure": {
        "core": {
            "email automation": 8,
            "outbound email": 8,
            "outbound email system": 9,
            "email sequence": 7,
            "email sequences": 8,
            "email infrastructure": 8,
            "email deliverability": 7,
            "reply detection": 6,
            "smartlead": 8,
            "n8n": 8,
            "cold email system": 8,
        },
        "supporting": {},
    },

    # G-Suite / Google Form / Apps Script automation builds (2026-09-13 run 2):
    # rowid 19167 'Automate Google Form Survey' + sibling 19240 'Build Google
    # Survey From Spreadsheet' (spreadsheet data -> multi-choice Google Form
    # via Apps Script/Forms API, linked response sheet) rejected
    # insufficient_signal -- scripted form/sheet automation is backend
    # integration work, consistent with the Make.com/Zapier family.
    "gsuite_automation": {
        "core": {
            "google form": 7,
            "google forms": 7,
            "apps script": 8,
            "google apps script": 8,
            "forms api": 7,
            "google sheet": 6,
            "google sheets": 6,
            "spreadsheet to form": 6,
            "survey from spreadsheet": 6,
        },
        "supporting": {
            # Goal A 6G lone-core supporting (2026-09-25 run 2): 5689 'Data
            # Entry Automation Script' was LLM-accepted backend with a lone
            # 'google sheets' core and ZERO supporting, so it burned a Gemini
            # call on every rerun. The API-integration deliverable is the
            # literal 'Excel and Google Sheets APIs' requirement. Deliberately
            # the specific API phrase, NOT the broader 'task automation'
            # (which collides on accepted 4473 'Custom Python Development
            # Help') and NOT bare 'data entry' (a data_analysis hard-reject
            # direction). Supporting-only; target reroutes backend->backend.
            "excel and google sheets apis": 5,
        },
    },

    # Affiliate/campaign tracking platform builds (2026-09-13 run 2): rowid
    # 19115 'Affiliate/Vendor Campaign Tracker MVP' (admin dashboard for
    # clients/campaigns/vendors, tracking links, conversions, postbacks,
    # revenue/profit) rejected core_negative_no_core_positive -- the
    # "performance marketing business" the software *serves* fired the
    # marketing negative while ZERO positive cores fired. The deliverable is
    # the tracking platform itself, not marketing services. Same class and
    # fix pattern as run-1 18638 'لوحة تحكم SaaS'. 'marketing' negative kept
    # for pure-marketing; build vocabulary now routes this SaaS to arbitration.
    "campaign_tracking": {
        "core": {
            "campaign tracker": 7,
            "campaign tracking": 7,
            "tracking platform": 7,
            "affiliate tracking": 7,
            "affiliate platform": 7,
            "performance marketing platform": 8,
            "tracking links": 7,
            "s2s postback": 8,
            "postback": 7,
            "conversion tracking": 7,
            "vendor tracking": 7,
        },
        "supporting": {
            "affiliate management": 4,
            "affiliate link": 3,
            "affiliate program": 4,
        },
    },

    # Data-pipeline/feed engineering. API pull -> transform (CSV) ->
    # publish as a live feed/ticker. 2026-09-04 run 34 fn_llm:
    # freelancer:40690663 'Real-time Data Integration for Webpage' only
    # matched frontend 'web development', Gemini had no backend candidate
    # and chose none. The Sharekhan API->CSV->live-feed task is backend
    # integration/scripting; explicit feed-pipeline cores claim it.
    "data_feed_pipelines": {
        "core": {
            "data integration": 8,
            "real-time data": 7,
            "real time data": 7,
            "live data": 7,
            "live feed": 6,
            "live feeds": 6,
            "live ticker": 6,
        },
        "supporting": {
            "csv": 2,
            "csv file": 2,
            "csv files": 2,
        },
    },

    # Restaurant-operations platform modules (2026-10-22 run 13
    # fn_deterministic recovery, rowid 20682 'All-in-One Restaurant
    # Software' -- table reservations, live inventory, staff scheduling,
    # QR ordering, role-based permissions, multi-location, POS
    # integration). The brief was rejected insufficient_signal in every
    # profile: it names a product, not a framework, so no profile had
    # vocabulary for it.
    #
    # The reviewed category is full_stack, which this engine can only
    # produce through LLM arbitration (full_stack/keywords.py is
    # intentionally empty). A deterministic specialist claim is still
    # the honest in-boundary fix: the deliverable is a server-side
    # operations platform (booking state, rota, stock levels, reorder
    # triggers), which is backend work.
    #
    # Deliberately narrow. 'booking system'/'reservation system' (75+
    # jobs) and 'staff scheduling'/'pos integration' were measured and
    # left OUT: they flip genuine website/mobile/employment posts.
    # 'table reservation(s)' was measured over 7 corpus jobs and keeps
    # every website/mobile job on its own profile (frontend scores
    # 26.0/32.4, mobile 3.8/10.0 -- both well clear of the backend
    # claim), and 'qr based ordering' fires on one job.
    "restaurant_ops_platform": {
        "core": {
            "table reservation": 7,
            "table reservations": 7,
            "qr based ordering": 7,
            "qr code ordering": 7,
        },
        "supporting": {},
    },

    # Crawler/scraper SCRIPT builds (2026-10-22 run 13 fn_deterministic
    # recovery, rowid 20280 'E-commerce Product Web Scraping' -- a reliable
    # script that collects product data from e-commerce sites and writes
    # clean JSON/CSV for a pricing dashboard). The job was rejected
    # title_core_negative_no_body_positive: data_analysis holds
    # 'scraping'/'web scraping'/'selenium'/'scraper' as CORE NEGATIVES
    # (crawling is not analysis), and the backend profile had no crawler
    # vocabulary at all, so NO profile claimed the job.
    #
    # Per LOKI_ACCEPTANCE_POLICY 10.16 the scraping itself is not the reject
    # criterion, the PURPOSE is (a pricing/BI crawl is in scope, a
    # sales-contact-list crawl is not), and a crawler SCRIPT is engineering
    # work, which is the backend category, while a delivered data file is
    # data_analysis.
    #
    # Only the concrete crawler libraries are counted here. The bare words
    # 'scraping'/'scraper'/'crawler' stay data_analysis negatives on purpose:
    # adding them here would let the two profiles claim the same job and
    # would hand the whole scraping class to backend without the policy
    # check the data_analysis negatives are there to force.
    #
    # Supporting tier, not core: a single library name is too thin to claim
    # a job (a spreadsheet export tool can name one library in passing), but
    # a brief that names a real library STACK ('Scrapy, BeautifulSoup or
    # Selenium') is a script build. Two names reach the backend
    # supporting-positive threshold (12), one does not, which is exactly
    # the corroboration rule the tier model exists for.
    "web_scraping": {
        "core": {},
        "supporting": {
            "scrapy": 6,
            "beautifulsoup": 6,
            "beautiful soup": 6,
        },
    },

    # No-code / low-code automation-platform engineering. Certified
    # routing rule (2026-09-04 run 34): Make.com and sibling
    # workflow-automation platforms are BACKEND integration canvases.
    # fn_guard freelancer:40691106 'Make.com Automated Invoicing Setup'
    # direct-selected frontend via an HTML invoice template and was
    # guard-suppressed; the deliverable is a Make.com scenario/blueprint
    # wired to a checkout event. Recurring family (12576/12936/13132).
    # 'webhook' stays OUT (2026-09-02 run 31 broad-collateral lesson).
    "automation_platforms": {
        "core": {
            "make.com": 8,
            "make scenario": 7,
            "make scenarios": 7,
            "make automation": 7,
            "make automations": 7,
            "make blueprint": 7,
            "make.com account": 8,
            "zapier": 7,
            "rpa": 6,
            "rpa automation": 7,
            # Business/factory-office automation-bot builds (2026-09-13 run 2):
            # rowid 19032 'Factory Office Automation Bots' (ERP database/task/
            # production/sales/stock/accounting automation) was hard-rejected on
            # 'lead generation' (removed from mobile_app/ai_ml HR, run 1 edit3
            # only removed it from backend). The task is backend integration/
            # automation scripting; 'automation bot(s)' plus the enterprise
            # negative 'erp' route it to arbitration.
            "automation bot": 7,
            "automation bots": 7,
            "business automation": 7,
            # NOTE: no bare 'erp system'/'erp software' positives here.
            # 2026-09-13 run 2 early collateral check: 19129 'Accounting
            # Manager' (employment reject) flips to arbitration because the
            # description's passing 'ERP system utilization' fires the
            # positive. 19032 routes to arbitration via 'automation bots'
            # alone (job describes building office automation bots), with
            # enterprise negative 'erp' providing the mixed signal.
        },
        "supporting": {},
    },

    # Auction/marketplace platform builds (VIN-search, live bidding,
    # membership, payments).
    "marketplace": {
        "core": {
            "auction platform": 8,
            "auction website": 8,
            "live auction": 8,
            "online auction": 8,
            "booking marketplace": 8,
            "marketplace development": 7,
        },
        "supporting": {
            "auction": 4,
            "مزاد": 4,
            "المزاد": 4,
            "online marketplace": 4,
        },
    },

    "crypto_exchange": {
        "core": {
            "crypto exchange": 8,
            "token ecosystem": 8,
            "centralized exchange": 8,
            "decentralized exchange": 8,
            "bep-20": 7,
            "order book": 7,
        },
        "supporting": {},
    },

    # Arabic WhatsApp/booking/database bot builds (2026-09-24 run 1 gate
    # review). Eight Arabic deterministic FNs had ZERO backend Arabic
    # vocabulary: 3811 (Python library booking assistant 'بيتون'),
    # 4019 (print-centre order automation & WhatsApp client replies),
    # 4240/4345 (BLS/MAFIFA appointment-booking bots, 'لقط مواعيد'),
    # 4438/4439 (teacher-database form system 'داتا بيس للمعلمين'),
    # 4599 (PDF uploader into WhatsApp groups), 5124 (WhatsApp auto-reply
    # bot 'الرد التلقائي'). All were rejected insufficient_signal without
    # ever reaching the LLM. These collocations route them to needs_gemini
    # (lone-core rule) so arbitration -- which already classifies them
    # correctly -- gets to see them. Bare 'بوت'/'واتساب'/'نظام' stay out
    # (Noise/wildcard collateral); only specific deliverable-collocations
    # are scored. Transliteration: 'بيتون/بايتون/بيثون/بايثون' = Python.
    "arabic_bot_booking": {
        "core": {
            "بوت واتساب": 6,
            "بوت واتس اب": 6,
            "بوت حجز مواعيد": 6,
            "بوت حجز المواعيد": 6,
            "لقط مواعيد": 7,
            "لقط المواعيد": 7,
            "حجز مواعيد": 6,
            "حجز موعد": 6,
            "الرد التلقائي": 6,
            "الرد الالي": 6,
            "رد تلقائي": 6,
            "جروبات واتساب": 6,
            "جروبات واتس اب": 6,
            "اتمتة طلبات": 6,
            "أتمتة طلبات": 6,
            "بيتون": 6,
            "بايتون": 6,
            "بيثون": 6,
            "بايثون": 6,
            "داتا بيس": 6,
            # English WhatsApp auto-reply / WhatsApp-bot collocation family
            # (2026-09-25 run 2 gate). rowid 5250 'WhatsApp Auto-Reply Assistant'
            # (auto-respond to client messages) missed deterministically: backend
            # core had only the ARABIC WhatsApp family (بوت واتساب/الرد التلقائي/
            # جروبات واتساب above) and ZERO scored English whatsapp.* / auto.*
            # reply vocabulary, so an English title never reached arbitration.
            # Mirrors that Arabic discipline exactly: bare 'whatsapp' is
            # supporting-only (booking/marketing/promotion collateral must stay
            # rejected via lone-supporting rule), bare 'auto reply' supporting-only
            # too; ONLY the deliverable collocations (auto-reply bot / WhatsApp
            # automation bot) are core. Same single-core dict as the Arabic
            # family (NO duplicate 'core' key -- a dup would silently drop the
            # Arabic family via dict-literal last-wins). NOISE untouched.
            "whatsapp auto reply": 6,
            "whatsapp auto.?reply": 6,
            "whatsapp.?auto.?reply": 7,
            "whatsapp bot": 6,
            "whatsapp.?bot": 6,
            "whatsapp automation": 5,
            "whatsapp.?automation": 5,
            "whatsapp chatbot": 6,
            "whatsapp.?chatbot": 6,
            "whatsapp messaging bot": 6,
            "whatsapp.?messaging.?bot": 5,
            "auto reply bot": 6,
            "auto.?reply.?bot": 6,
            "automated whatsapp reply": 5,
            "automated.?whatsapp.?reply": 5,
            "whatsapp auto responder": 5,
            "whatsapp.?auto.?responder": 5,
            "reacciones automáticas": 7,
            "atención automática": 7,
        },
        "supporting": {
            "whatsapp": 3,
            "whats app": 3,
            "auto reply": 3,
            "auto.?reply": 3,
            "whatsapp api": 3,
            "whatsapp.?api": 3,
        },
    },

    # Arabic admin/management-system builds (2026-09-24 run 1 gate review).
    # Mirrors of frontend 'نظام ادارة'/'سيستم ادارة'/'لوحة تحكم' (منصة ويب
    # CORE-in-frontend-and-backend pattern): 4196 (Umrah agency admin),
    # 4843 (store admin), 4848 (bank admin), 5075 (full platform + payment
    # gateway integration 'بوابات دفع' + domain/email hookup 'ربط الدومين')
    # were all rejected insufficient_signal for missing Arabic vocabulary.
    # Two direct matches (frontend + backend) -> needs_gemini -> full_stack
    # arbitration; 5075's backend-side integration terms add the second
    # direct match. Bare نظام/موقع/منصة/متجر stay NOISE.
    "arabic_admin_systems": {
        "core": {
            "نظام ادارة": 7,
            "سيستم ادارة": 7,
            "نظام إدارة": 7,
            "نظام ادراه": 7,
            # Run 7 (2026-10-12): rowids 15387/15391 (إنشاء نظام إداري مصغر
            # لمحل صيانة جوالات ... لوحة تحكم/قاعدة بيانات/ربط الطابعة
            # والواتساب) were FNs -- 'نظام اداري' (administrative system,
            # the adjective form) was uncovered while only the nominal
            # 'نظام ادارة'/'نظام إدارة' existed. Same admin/business-system
            # build class.
            "نظام اداري": 7,
            "نظام إداري": 7,
            # 2026-10-08 run-4 audit: rowid 11281 (نظام مراقبة كاميرات بواجهة
            # ويب مع تسجيل/متابعة) and 11318 (نظام حضور وانصراف مع كشف وجه)
            # missed backend; monitoring/attendance admin systems are server
            # build work.
            "نظام مراقبة": 7,
            "نظام حضور": 7,
        },
        "supporting": {
            "لوحة تحكم": 4,
            "لوحه تحكم": 4,
            "بوابات دفع": 6,
            "بوابه دفع": 6,
            "ربط الدومين": 6,
            "ربط دومين": 6,
        },
    },

    # 2026-10-08 run-4 audit: English admin/business-platform cores mirror
    # arabic_admin_systems for English postings. Rowid 11334 'Store
    # Management System' was rejected No-Matching-Keywords across the board.
    "admin_business_systems": {
        "core": {
            "store management": 7,
            "loan management": 7,
            # 2026-10-08 run-4 audit: 11539 'ربط متجر الكتروني في مواقع خارجية'
            # (ecom API integration/linking store) — API/backend integration.
            "ربط متجر الكتروني": 7,
            # 2026-10-08 run-4 audit: 12172 campus placement recruitment
            # platform, 12285 WhatsApp appointment/booking system with
            # reports ('Gestor de Citas').
            "recruitment platform": 7,
            "gestor de citas": 7,
            "booking system": 6,
            "appointment system": 6,
            # 2026-10-08 run-4 audit: 11876 create/configure Telegram bot with
            # forwarding/FAQ — backend logic, persistence, webhook/router.
            "telegram bot": 8,
        },
        "supporting": {},
    },
}


# Negative evidence: other software domains to avoid overlap.
NEGATIVE_KEYWORDS = {

    # Self-promotion / service-advertising posts (2026-10-08 run-4 audit,
    # rowid 11488): a backend freelancer ad ("looking for freelance
    # projects", AI app development) notify_directly'd because it stuffed
    # backend vocabulary. Freelancer-marketing phrases are not client
    # requests; the negative tips the post to arbitration, where
    # profile.py rejects absent a concrete client deliverable.
    "self_promotion": {
        "core": {
            "looking for freelance projects": 8,
            "i specialize in": 6,
            "my portfolio": 6,
        },
        "supporting": {},
    },

    # Recruitment/staffing ads are employment offers, not project gigs.
    "recruitment": {
        "core": {
            "staff augmentation": 8,
        },
        "supporting": {},
    },

    # Employment/admin role postings (not freelance dev projects). These
    # match generic backend keywords (databases/auth/architecture/erp) but
    # are hiring for in-house roles.
    "employment_roles": {
        "core": {
            "accountant": 8,
            "senior accountant": 8,
            "ar accountant": 8,
            "billing accountant": 8,
            "chief accountant": 8,
            "payroll specialist": 8,
            "hr coordinator": 8,
            "hr operations specialist": 8,
            "administrative specialist": 8,
            "administrative manager": 8,
            "customer service representative": 8,
            "customer service specialist": 8,
            "call center agent": 8,
            "receptionist": 8,
            "office manager": 8,
            "business development executive": 8,
            "sales representative": 8,
            "sales specialist": 8,
            "proposal engineer": 8,
            "medical sales representative": 8,
            "bookkeeper": 8,
            "xero bookkeeper": 8,
            "quickbooks bookkeeper": 8,
            "appointment setter": 8,
            "cold caller": 8,
            "cold calling": 7,
            "recruitment partner": 8,
        },
        "supporting": {},
    },

    "writing_content": {
        "core": {
            "copywriter": 14,
        },
        "supporting": {},
    },

    "nocode_platforms": {
        "core": {
            "power apps": 8,
            "power platform": 8,
            # 2026-08-28 audit: freelancer:40676123 "Adalo App Logic Revamp"
            # (a no-code logic-FIXING gig, explicitly "NOT build-from-scratch")
            # direct-selected backend via rbac/access-control cores. Adalo is
            # the specific no-code platform; keeps the FP from the direct
            # notify path (guard happened to suppress it, but the classifier
            # should not have accepted deterministically).
            "adalo": 8,
            # 2026-10-08 run-4 audit, rowid 11855 (Zoho Deluge order-entry
            # for a kiosk): pure low-code configuration that direct-selected
            # backend via zoho/booking cores. Deluge is a proprietary
            # low-code language; the negative forces arbitration so the
            # profile rejects config-only work.
            "deluge": 8,
            # 2026-10-22 run 13 fn_llm recovery, rowid 20513 'Newgen Low-Code
            # App Specialist Needed' (a Newgen application that ships to
            # browsers and to the Newgen mobile container). 'Newgen' is the
            # platform name of the same class as Adalo/Deluge/Power Apps
            # above, and this group is a NEGATIVE group: a low-code platform
            # job must never be auto-delivered as backend, it has to reach
            # arbitration, where profile.py's arbitration_context decides
            # whether a low-code APPLICATION BUILD is in scope (it is) and
            # whether the job is really full_stack.
            # Production phrase count: 1 job (20513 itself).
            "newgen": 8,
        },
        "supporting": {},
    },

    "frontend": {
        "core": {
            "react": 8,
            "reactjs": 8,
            "react.js": 8,
            "nextjs": 8,
            "next.js": 8,
            "vue": 8,
            "vuejs": 8,
            "vue.js": 8,
            "angular": 8,
            "angularjs": 8,
            "svelte": 8,
            "sveltejs": 8,
            "html": 6,
            "css": 6,
            "scss": 6,
            "sass": 6,
            "tailwind": 6,
            "tailwindcss": 6,
            "bootstrap": 6,
            "material ui": 6,
            "chakra ui": 6,
            "frontend": 7,
            "front-end": 7,
            "front end": 7,
            "landing page": 8,
            "landing pages": 8,
            "portfolio website": 7,
            "personal website": 7,
            "responsive design": 6,
            "responsive web": 6,
            "figma to code": 7,
            "figma to html": 7,
            "figma to react": 7,
            "wordpress": 8,
            "woocommerce": 8,
            "shopify": 8,
            "webflow": 7,
            "wix": 7,
            "elementor": 7,
            "divi": 7,
        },
        "supporting": {
            "javascript": 3,
            "typescript": 3,
            "ui implementation": 4,
            "pixel perfect": 4,
            "browser": 2,
            "web app": 4,
            "web application": 4,
        },
    },

    "mobile": {
        "core": {
            "flutter": 8,
            "dart": 7,
            "react native": 8,
            "swift": 7,
            "swiftui": 7,
            "uikit": 7,
            "kotlin": 7,
            "jetpack compose": 7,
            "android": 6,
            "android studio": 7,
            "ios": 6,
            "iphone": 6,
            "ipad": 6,
            "xcode": 7,
            "mobile app": 7,
            "mobile application": 7,
            "app store": 5,
            "google play": 5,
        },
        "supporting": {
            "cross-platform": 3,
            "cross platform": 3,
            "ionic": 4,
            "capacitor": 4,
            "cordova": 4,
            "firebase": 3,
            "supabase": 3,
        },
    },

    "game": {
        "core": {
            "unity": 8,
            "unity3d": 8,
            "unreal engine": 8,
            "unreal": 7,
            "ue5": 8,
            "ue4": 8,
            "godot": 8,
            "game design": 8,
            "game development": 8,
            "game dev": 7,
            "gameplay": 7,
            "game mechanic": 7,
            "game mechanics": 7,
            "game programmer": 7,
            "game developer": 7,
            "indie game": 7,
            "mobile game": 7,
            "pc game": 6,
            "console game": 6,
            "game prototype": 7,
            "تصميم لعبة": 7,
            "برمجة ألعاب": 7,
            "تطوير ألعاب": 7,
            "مطور ألعاب": 7,
        },
        "supporting": {
            "game level": 3,
            "level design": 3,
            "game world": 3,
            "game ai": 3,
            "npc": 2,
            "inventory system": 2,
            "quest system": 3,
            "dialogue system": 3,
            "game physics": 3,
            "collision detection": 3,
            "game state": 2,
            "game save": 2,
            "save system": 2,
            "game balance": 3,
            "game economy": 3,
            "microtransaction": 2,
            "in-app purchase": 2,
            "game monetization": 3,
        },
    },

    "enterprise": {
        # CRM integration/customization builds are legitimate work
        # (customization IS work for a linked business function).
        # 'crm' demoted core->supporting (2026-08-29 audit): the core
        # token was title-killing the whole WhatsApp/CRM/AI-bot class
        # (e.g. rowid 10758, a WhatsApp AI-bot + CRM build).
        "core": {
            "erp": 7,
            "wms": 7,
            "saas": 6,
            "netsuite": 7,
            "business central": 7,
            "dynamics 365": 7,
        },
        "supporting": {
            "crm": 4,
            "mvp": 3,
            "software development": 4,
            "admin panel": 4,
            "control panel": 3,
            "admin dashboard": 4,
            "user management": 4,
            "inventory management": 4,
        },
    },

    "data_analysis": {
        "core": {
            "data analysis": 8,
            "data analyst": 8,
            "power bi": 8,
            "tableau": 8,
            "business intelligence": 7,
            "business analyst": 7,
            "financial analysis": 8,
            "financial analyst": 8,
            "looker": 7,
            "looker studio": 7,
            "qlik": 7,
            "تحليل بيانات": 8,
            "محلل بيانات": 8,
            "تحليل مالي": 8,
        },
        "supporting": {
            "excel": 4,
            "pivot table": 4,
            "dashboard": 3,
            "analytics": 2,
            "kpi": 3,
            "reporting": 2,
            "etl": 3,
        },
    },

    "ai_ml": {
        "core": {
            "machine learning": 8,
            "deep learning": 8,
            "neural network": 7,
            "tensorflow": 8,
            "keras": 7,
            "pytorch": 8,
            "scikit-learn": 8,
            "sklearn": 8,
            "nlp": 7,
            "natural language processing": 7,
            "computer vision": 7,
            "llm": 7,
            "large language model": 7,
            "openai": 7,
            "gpt": 6,
            "data science": 8,
            "data scientist": 8,
            "predictive model": 7,
            "forecasting model": 7,
            "recommendation system": 7,
            "recommendation engine": 7,
        },
        "supporting": {
            "chatgpt": 3,
            "transformer": 3,
            "regression": 3,
            "classification": 3,
            "clustering": 3,
            "random forest": 4,
            "xgboost": 4,
            "lightgbm": 4,
            "hugging face": 4,
            "langchain": 4,
            "rag": 3,
            "fine-tuning": 4,
            "fine tuning": 4,
            "model training": 4,
        },
    },

    "education": {
        "core": {
            "teach": 7,
            "teaching": 7,
            "teacher": 7,
            "tutor": 7,
            "tutoring": 7,
            "مدرب": 6,
            "تعليم": 6,
            "تعليمي": 6,
            "معلم": 6,
            "مدرس": 6,
        },
        "supporting": {
            "mentor": 3,
            "mentoring": 3,
            "training": 3,
            "course": 3,
            "courses": 3,
            "curriculum": 3,
            "lesson": 2,
            "lessons": 2,
            "student": 2,
            "students": 2,
        },
    },
    "marketing": {
        # Negative-core placement (not HARD_REJECT): these phrases occur
        # inside genuine build scopes; pure-marketing gigs still reject.
        "core": {
            "translation": 8,
            "google ads": 8,
            "facebook ads": 8,
            "digital marketing": 8,
            "lead generation": 8,
            "lead gen": 7,
            "lead generating": 7,
            "lead generator": 7,
            "lead generators": 7,
            "generación de leads": 7,
            "جلب العملاء": 7,
        },
        "supporting": {},
    },
}


# Hard rejects: unrelated work rejected when no positive signal exists.
HARD_REJECT_KEYWORDS = {
    # Run 9 (2026-10-15, user decision): presentation / PowerPoint deck design
    # is out of scope. Mirrored into every deterministic category so a deck job
    # cannot be delivered by whichever category claims it first. DB-wide
    # word-boundary screen: flips only 4 accepted graphic_design deck jobs
    # (rowids 15455, 15359, 6317, 4993). See LOKI_ACCEPTANCE_POLICY.md.
    "عرض تقديمي",
    "عروض تقديمي",
    "برزنتيشن",
    "برزينتيشن",
    "بوربنت",
    "تصميم عرض تقديمي",
    "تصميم برزنتيشن",
    # Data-entry/illustrator TOKENS intentionally NOT hard-rejected here:
    # platform builds enumerate them as target-user roles
    # (freelancer:40676186 Perancangan Aplikasi Freelancer listed Data
    # Entry/Illustrator and every category hard-rejected, blocking
    # arbitration of a genuine Laravel/Node/MySQL build). Pure data-entry
    # work still rejects via insufficient_signal in all categories and the
    # data_analysis automation negatives; graphic-design work rejects in
    # data_analysis. Arabic protection kept via the إدخال بيانات family in
    # data_analysis negatives.
    "graphic design",
    # 'photoshop' removed (2026-10-08 run-4 audit, rowid 12143): a
    # Laravel/Firebase employee platform post that ENUMERATED a
    # Photoshop-retoucher target user hard-rejected in every category
    # before arbitration could see the real backend deliverable. Platform
    # builds name target-user roles; role tokens must reach arbitration
    # (see the data-entry/illustrator note at the top of this block).
    "video editing",
    "motion graphics",
    "backlink",
    "backlinks",
    "link building",
    "copywriting",
    "commission only",
    "عمولة فقط",
    "volunteer",
    # Run 7 (2026-10-12): the bare "unpaid" token was narrowed to explicit
    # unpaid-work phrasings. It hard-rejected rowid 14984 (a genuine SaaS
    # build) via the incidental phrase "unpaid custom development work", and
    # it also defeated the policy 10.4 internship carve-out. A job that merely
    # says "unpaid internship" now reaches the decision table.
    "unpaid work",
    "unpaid role",
    "unpaid position",
    "unpaid job",
    "unpaid vacancy",
    "unpaid opportunity",
    "work without pay",
    "متطوع",
    "بدون مقابل",
    # Recurring SMM-reseller storefront spam (8 corpus occurrences,
    # all rejected); hard-rejected so reposts don't burn arbitration
    # calls now that store-build collocations became positive cores.
    "خدمات smm",
    "letter writing", "request letter",
    # PCB/hardware engineering gigs reach backend via generic api/db vocab.
    "pcb",
    # Gambling/real-money gaming products are out of scope (policy block).
    "gambling", "casino", "igaming", "jackpot", "poker", "roulette",
    "blackjack", "satta matka", "spin and win", "spin win", "lucky jet",
    "sportsbook", "sports betting", "slot machine",
    # Dating/online-matchmaking apps and platforms are out of scope
    # (policy block, 2026-09-13): same as gambling -- ALWAYS reject.
    # Corpus sweep (latest-1000): phrase hits only dating jobs; bare
    # 'dating' also matches 19087 'history dating back to 2002' (innocent,
    # kept OUT); bare 'matchmaking' kept OUT (game_dev positive).
    "dating app", "dating apps", "online dating", "dating site",
    "dating website", "dating platform", "dating service",
    "matchmaking app", "matchmaking platform",
    "موقع تعارف", "تطبيق تعارف",
    # lottery/lotto added 2026-08-28 run 20: full-corpus sweep found 1
    # historical ACCEPTED 'Automated Lottery' backend job (rowid 8863);
    # unambiguous gambling, 0 window / 0 corpus innocent collateral.
    "lottery", "lotto",
    # Adult/18+ web-content products are out of scope (policy block,
    # 2026-08-29 run 22). freelancer:40677922 'Website Development'
    # (porn site build modelled on beeg.com: uploader roles, paysite
    # tags, VR player) was keyword_direct NOTIFIED as frontend/full_stack
    # and DELIVERED -- fp_delivered. Full-corpus: these tokens have 0
    # accepted collateral in any category (historical adult/escort jobs
    # all already rejected). 'nsfw' added 2026-08-29 run 23 -- full-corpus
    # impact is exactly 2 jobs: freelancer:40660265 (ai_ml, ACCEPTED
    # pre-policy, explicit PG violation: 'AI mini-series ... along with
    # NSFW variants') and freelancer:40641766 (already rejected); both
    # llm-arbitrated so replay-safe.
    "porn", "paysite", "paysites", "beeg", "nsfw",
    "adult site", "adult website",
    "escort service", "escort services",
    # companion-rental / rental-boyfriend / escort-style booking platforms are
    # adult-adjacent and OUT OF SCOPE (2026-09-02 run 31). full_stack delivered
    # FPs 12635/12717 + rejected siblings 12329/12602/12692. Narrow phrases
    # only (deliberately NOT bare 'companion'/'escort' - care-companion /
    # dating collateral risk).
    "rental boyfriend", "boyfriend rental", "rent-a-boyfriend",
    "rental companion", "companion rental",
    "betting", "wager", "wagering",
    "1xbet", "dragon tiger", "dragon vs tiger",
    "quotex", "iq option", "binary options", "olymptrade", "pocket option",
    # Arbitration-none sweep (2026-08-26 run 14): 0 accepted corpus hits.
    "video player",
    # 'lead generation' REMOVED from hard reject (2026-09-13 run 1):
    # 18789 'AI-Driven Law Firm CRM Automation' (Docker/RPA/deployment
    # CRM build) was hard-rejected on one marketing mention -> fn_det.
    # The marketing negative-core 'lead generation' (8) stays, so genuine
    # builds reach mixed_core_signals -> needs_gemini -> arbitration,
    # while pure lead-gen/marketing gigs still reject there.
    "google ads",
    "facebook ads",
    "task creator",
    "software testing consultant",
    # 'digital marketing' NOT hard-rejected (2026-08-28 audit): same
    # enumeration-misfire pattern as data entry/illustrator
    # (freelancer:40676186). Marketing negative core still rejects pure
    # marketing; build+marketing hybrids route to arbitration.
    # Hardware/IoT/firmware manufacturing is out of scope (same rationale
    # as mobile_app).  Rowid 13128 reached backend via guard; hard-rejecting
    # at keyword layer avoids wasting Gemini API calls.
    "wearable electronics", "embedded firmware",
    # Arbitration-none sweep (2026-09 run-c audit): deterministic rejects for
    # the 53 single-arb none jobs. Validated via clear_keyword_profile_cache
    # replay over DB-accepted + window-accepted + 5 flip-risk rows: 0 flips,
    # no change to flip-risk 3810/3912/3969/4184/4387 (still arbitration).
    # 'technical interviewer' narrowed to 'technical interviewer needed'
    # (2026-09-24 Goal-A regression fix): bare phrase falsely hard-rejected
    # freelancer:40730825 'Python/Django Technical Interviewer' (recorded
    # backend/Accepted, HEAD->notify_directly); '... needed' still catches the
    # staffing/repost spam ("Senior Technical Interviewer Needed") without
    # blocking genuine developer-stack interviewer gigs.
    "ticket buying", "zoominfo", "executive assistant", "digital growth",
    "media buyer", "noon listing", "amazon & noon", "internal audit",
    "cost engineer", "electrical tendering", "warehouse supervisor",
    "wearhouse supervisor", "presales", "technical interviewer needed",
    "coding interview", "lead generation expert", "colour prediction",
    # 'race predictor'/'garmin' REMOVED from hard reject (2026-09-24 fn_llm
    # pass): 4996 'Garmin Forerunner Race Predictor Connect IQ watch app'
    # (recorded needs_gemini/data_feed_pipelines+frameworks, Gemini none) is
    # a genuine wearable-software build (Connect IQ SDK, not firmware
    # manufacturing). Removing the phrases restores it to arbitration; only
    # rowid 4996 in the frozen corpus hits them. 'sunroof'/'spoiler' stay:
    # 5040 car-modification install must keep rejecting.
    "sunroof", "spoiler",
    "chief financial officer", "account receivable", "sales partner",
    "data linking", "meta tiktok",
    "usdt flash", "trc20 flash", "flash engine", "flash window",
    "spoof resistant", "programmed reversal", "flashed amount",
    "hyip", "hyiplab", "high yield investment",
    "high yield investment website", "high yield investment program",
    "high yield investment plan",
    "earn commission", "commission bringing", "referral commission",
    "referral fee", "collect your share", "refer clients",
    "pass along opportunities", "partner with my development team",
    "اليكم اخر ابداعات", "معرض اعمالي", "اعمالي السابقة", "اعمال سابقة",
    # 6N single-arb none -> deterministic reject (2026-09-25 run 2). Three
    # employment role postings reached arbitration on odoo/oracle cores.
    # Screened at word boundary against all 2051 DB-accepted jobs: 0 hits.
    # 'it systems administrator' also converts rowid 3198 (already rejected).
    "sales development representative", "it systems administrator",
    "billing executive",
    # Bookkeeping / accounting-operations SERVICE, not integration build
    # (2026-10-05 run 3, rowid 11024 'ادارة المحاسبة لمتاجر الكترونية في منصة
    # سلة و نظام Zoho Books'). It reached backend on the bare 'zoho' core
    # positive (weight 7) alone; the engagement is establishing the chart of
    # accounts, advising on automating accounting operations, and reconciling
    # a month of books. 'zoho' itself stays a valid core positive -- real
    # Zoho API integration work is still backend. Only the Arabic bookkeeping
    # collocations are hard-rejected.
    "شجرة الحسابات",
    # Self-promotion / product sale in English (2026-10-05 run 3, rowid 11160
    # 'Next-Level E-Commerce Complete System'): 'I am offering a complete,
    # production-ready full-stack e-commerce system ... suitable for any brand,
    # startup, or market worldwide' + a WHAT'S INCLUDED feature list. Acceptance
    # policy 3: not a job at all. The guard ran and returned notify; the
    # Arabic self-promotion hard rejects above already cover the other side.
    "i am offering a complete", "suitable for any brand",

    # Growth / conversion analytics for an existing product (2026-10-05 run 3,
    # rowid 11162 'Mobile App Sales Boost'). Blocking mobile_app alone was not
    # enough -- the posting re-routed here and was still delivered. Acceptance
    # policy 2 excludes analysing someone else's existing software. Same
    # narrow-phrase discipline as the mobile_app 'lead generation' /
    # 'digital marketing' notes: backend work that merely mentions a funnel or
    # an A/B test must still reach arbitration.
    "conversion funnel", "a/b test",

    # Self-promotion / seller-pitch posts delivered as jobs (2026-10-20 run
    # 12, fp_delivered). Three window jobs were freelancer ads, not client
    # requests:
    #   - 19714 'Sales-focused Web Application Development' ("I can help you
    #     design and develop... My recommendation is to begin with...") --
    #     a seller's pitch, delivered full_stack.
    #   - 19706 'BharatGram.live: India's Social Media Site Development' --
    #     a company description with no request/deliverable, delivered.
    #   - 19511 'Text Classifier Deployment...' ("I recently built a
    #     decoder-only Transformer classifier...") -- a portfolio write-up,
    #     delivered ai_ml (same phrases mirrored there).
    # Phrase screen (window): each phrase hits exactly its 1 target job;
    # 0 accepted collateral. Mirrored into frontend + ai_ml.
    "i can help you design", "my recommendation is to begin",
    "i recently built",
    # REMOVED run 12 (collateral/dead weight): 'catalogue of automotive
    # parts' (19669) -- the backend hard-reject let pre-existing frontend
    # shopify/woocommerce positives win, turning a correct arbitration
    # block into a new false delivery; and 'twitch drops'/'claimdroprewards'/
    # 'dropinstanceid' (19598) -- the backend reject only drifted the job to
    # data_analysis (still delivered), so the suppressors achieved nothing.
    # Both reverted to preserve the arbitration block / baseline behavior.
    # Single bug-fix in an existing codebase = maintenance, excluded by
    # policy 10.9 (2026-10-20 run 12, rowid 19572 'Fix Safari Camera WebRTC
    # bug for PHP site' delivered backend). Exact phrase only; 1 window hit;
    # 0 accepted collateral.
    "fix safari camera", "webrtc bug",
    # Mirrored frontend WordPress/Elementor maintenance+bug-fix phrases
    # (run 12) so a maintenance job re-routing to backend still rejects.
    # 'compatibility fix' REMOVED run 12: collateral on 19475 (a genuine
    # legal-app build whose text reads '...security and compatibility fix
    # critical issues...'); the exact WordPress case (19698) is still caught
    # by 'plugin compatibility'.
    "plugin compatibility",
    "quote form without", "wordpress fixes",
    "not a complete redesign", "small maintenance",
    "تسريع الموقع", "حل مشاكل", "وقف تحديث",
}


# Noise: intentionally unscored terms that are too ambiguous to classify.
NOISE_KEYWORDS = {
    "system", "systems",
    "platform", "platforms",
    "api",
    "app", "apps", "application", "applications",
    "user", "users",
    "roles", "permissions",
    "نظام", "أنواع",
    "منصة", "منصات",
    "برنامج", "برامج", "برمجية",
    "موقع", "مواقع",
    "متجر", "متاجر",
    "واجهة", "تكامل", "التوثيق",
    "جوال", "موبايل",
    "المستخدمين",
    "صلاحيات",
}


# Runtime invariant: noise terms must never enter scored vocabulary.
def _all_scored_keywords():
    for polarity in (POSITIVE_KEYWORDS, NEGATIVE_KEYWORDS):
        for category in polarity.values():
            for tier in ("core", "supporting"):
                for kw in category.get(tier, {}):
                    yield kw


_collision = NOISE_KEYWORDS.intersection(_all_scored_keywords())
if _collision:
    raise AssertionError(
        "The following NOISE_KEYWORDS were found inside a scored "
        "(core/supporting) dict — this reintroduces the false-positive/"
        "false-negative bug the tiered model was designed to prevent: "
        f"{sorted(_collision)}"
    )
