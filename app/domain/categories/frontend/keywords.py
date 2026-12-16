# Frontend Development category — tiered classifier vocabulary
#
# Core keywords are strong standalone evidence; supporting keywords require
# aggregation. NOISE_KEYWORDS are excluded from scoring entirely.

# Positive evidence: Frontend Development / UI Implementation / Web UI.
POSITIVE_KEYWORDS = {

    "frameworks": {
        "core": {
            "react": 9,
            "reactjs": 9,
            "react.js": 9,
            "nextjs": 9,
            "next.js": 9,
            "vue": 9,
            "vuejs": 9,
            "vue.js": 9,
            "angular": 9,
            "angularjs": 9,
            "svelte": 9,
            "sveltejs": 9,
            "solidjs": 8,
            "preact": 8,
            "qwik": 8,
        },
        "supporting": {
            "redux": 4,
            "zustand": 4,
            "pinia": 4,
            "vuex": 4,
            "ngrx": 4,
            "recoil": 4,
            "jotai": 4,
            # Goal A lone-core supporting (2026-09-24 Goal-A audit):
            # 5066 'Líder Técnico / Team Lead + Programador' (Spanish React
            # team-lead) was lone-core react < 5 -> needs_gemini despite a
            # wholly-frontend deliverable. Delivery-identical reroute only.
            "proyectos desarrollados con react": 5,
        },
    },

    "styling": {
        "core": {
            "tailwind": 8,
            "tailwindcss": 8,
            "bootstrap": 7,
            "material ui": 8,
            "mui": 7,
            "chakra ui": 7,
            "shadcn": 8,
            "shadcn ui": 8,
            "ant design": 7,
            "antd": 7,
            "styled components": 7,
            "emotion": 6,
            "sass": 7,
            "scss": 7,
            "css modules": 7,
            "gsap": 6,
        },
        "supporting": {
            "less": 3,
            "responsive design": 4,
            "responsive web": 4,
            "mobile first": 3,
            "grid layout": 3,
            "flexbox": 3,
            "css grid": 3,
            "animation": 2,
            "transitions": 2,
        },
    },

    "ui_ux": {
        "core": {
            "frontend": 8,
            "front-end": 8,
            "front end": 8,
            "ui development": 8,
            "ui implementation": 8,
            "figma to code": 9,
            "figma to html": 9,
            "figma to react": 9,
            "figma to vue": 9,
            "figma to angular": 9,
            "figma to next": 9,
            "figma to svelte": 9,
            "figma to tailwind": 9,
            "figma to component": 9,
            "figma to page": 9,
            "figma to ui": 9,
            "figma to web": 9,
            "figma to app": 9,
            "figma to dashboard": 9,
            "figma to landing": 9,
            "figma to website": 9,
            "figma to prototype": 9,
            "figma to mockup": 9,
            "figma to design": 9,
            "figma to pixel": 9,
            "figma to screen": 9,
            "figma to view": 9,
            "figma to layout": 9,
            "figma to interface": 9,
            "figma to element": 9,
            "figma to section": 9,
            "figma to block": 9,
            "figma to widget": 9,
            "figma to card": 9,
            "figma to form": 9,
            "figma to table": 9,
            "figma to modal": 9,
            "figma to popup": 9,
            "figma to menu": 9,
            "figma to sidebar": 9,
            "figma to header": 9,
            "figma to footer": 9,
            "figma to nav": 9,
            "figma to navbar": 9,
            "pixel perfect": 8,
            "pixel-perfect": 8,
            "pixel by pixel": 8,
            "design to code": 8,
            "mockup to code": 8,
            "design implementation": 8,
            "ui from figma": 8,
            "ui from design": 8,
            "ui from mockup": 8,
            "ui from prototype": 8,
        },
        "supporting": {
            "exact match": 3,
            "ui": 3,
            "ux": 3,
            "user interface": 3,
            "user experience": 3,
            "design system": 4,
            "component library": 4,
            "storybook": 4,
        },
    },

    "web_platforms": {
        "core": {
            "wordpress": 8,
            "woocommerce": 7,
            "shopify": 7,
            "webflow": 8,
            "wix": 7,
            "squarespace": 6,
            "elementor": 7,
            "divi": 6,
            "framer": 7,
            "duda": 7,
            "ثيم سلة": 6,
            "ثيمات سلة": 6,
            # Arabic e-store build-intent collocations (2026-08-24 audit).
            # Corpus: 'انشاء متجر' ~10 unique gigs, mostly genuine builds
            # (7881 accepted; SMM-spam variant now killed by hard reject);
            # 'تطوير متجر' Shopify/Next.js store builds (2767, 5628);
            # 'تصميم متجر' Silla/Zid store design+dev class.
            "انشاء متجر": 7,
            "تطوير متجر": 7,
            "تصميم متجر": 7,
            # Attached-prefix (لـ) surface form of تصميم متجر.
            "لتصميم متجر": 7,
            # Arabic site-build collocations (2026-08-28 run 20 audit):
            # mostaql:1272540 'متخصص في انشاء المواقع الاعلانات المبوبة'
            # (classified-ads website: membership, balance, ads, chats,
            # ratings, payments, QR, delivery reps) was deterministically
            # REJECTED -- no site-build vocabulary matched while
            # 'موقع'/'مواقع' stay in NOISE_KEYWORDS by design.
            "انشاء المواقع": 7,
            # Singular build phrase (2026-08-29 audit): 'انشاء موقع' fires
            # at word/start-of-text boundaries, whereas the و-prefixed
            # 'وانشاء المواقع' never forms under \b boundary matching.
            # Recovers the Arabic singular website-build class
            # (انشاء موقع / انشاء موقع الكتروني).
            "انشاء موقع": 7,
            # Arabic 'edit/modify a store' core (2026-09-13 run 2): rowid
            # 19130/19133 'تعديل على متجر سلة بإزالة رابط' (remove a custom
            # footer link from a Salla store theme -- custom theme-code edit,
            # not a settings toggle) rejected No-Matching-Keywords. задача
            # is a real (if tiny) frontend code edit. Bare 'تعديل' stays
            # out; edits that are store-SETTING/content-level (إضافة منتج)
            # keep rejecting via insufficient signal.
            "تعديل متجر": 6,
            "تعديل على متجر": 6,
            "إزالة رابط": 5,
            "ازالة رابط": 5,
            # Arabic "make a website" build verb (2026-08-31 run 27):
            # user-flagged nafezly:54287 'مطلوب عمل موقع Portfolio' + 11
            # sibling site-build FNs (bakery/books/jewelry/landing/company)
            # rejected for missing vocabulary; 'موقع' stays NOISE by design.
            # Zero accepted collateral (1 accepted 9987 = legit frontend).
            "عمل موقع": 7,
            "الاعلانات المبوبة": 7,
            # Compound verb-chain forms of تصميم متجر (verb + وتجهيز).
            "تصميم وتجهيز متجر": 7,
            "لتصميم وتجهيز متجر": 7,
            # Arabic Salla store BUILD-intent collocations (2026-08-28
            # audit). Corpus: mostaql:1272458 'تصميم وتأسيس متجر إلكتروني
            # على منصة سلة' rejected -- bare-platform support words
            # (منصة سلة + متجر إلكتروني + سله) totaled 8 < the 12
            # arbitration bar, and 'انشاء متجر' never forms contiguously
            # ('إنشاء وإعداد المتجر' normalizes to 'انشاء واعداد المتجر').
            # 'تأسيس متجر' 1/1 (ؤ->و normalize) build intent.
            "تصميم وتأسيس متجر": 7,
            "تأسيس متجر": 7,
            # Arabic transliteration: simple info/landing page builds.
            "صفحة تعريفية": 6,
            "ووردبريس": 7,
            "الووردبريس": 7,
            "وورد بريس": 7,
            "وردبيرس": 7,
            "ووردبيرس": 7,
            "وورد بيرس": 7,
            "وردبريس": 7,
            "ورد بريس": 7,
            "شوبيفاي": 7,
            "ووكومرس": 7,
            "e-commerce website": 7,
            "e-commerce site": 7,
            "e-commerce store": 7,
            "ecommerce website": 7,
            "ecommerce site": 7,
            "ecommerce store": 7,
            "multi vendor": 6,
            "متعددة التجار": 6,
            "متعدد التجار": 6,
            "موقع إلكتروني": 6,
            "مواقع إلكترونية": 6,
            "تصميم موقع": 6,
            # 2026-10-08 run-4 audit: rowid 12339 digital-library web
            # prototype ('مكتبة رقمية'), rowid 12342 Turkish product
            # catalog site ('Web Sitesi').
            "مكتبة رقمية": 7,
            "web sitesi": 7,
            # Arabic 'design & program a website' collocation (2026-08-31):
            # cafe site FNs (11501/11522), contractor, restaurant-with-menu
            # (6019/6020), WordPress 8534 sister of accepted 8532.
            # Normalized: ة→ه folds 'تصميم وبرمجة' to 'تصميم وبرمجه'.
            "تصميم وبرمجة موقع": 7,
            # Arabic 'design & develop a website' collocation (2026-08-31):
            # FNs: 1857/2425/2991 (company/corp sites), 1405 (tourism).
            "تصميم وتطوير موقع": 7,
            # 2026-10-08 run-4 audit: rowid 11527 'تطوير وتصميم موقع إلكتروني
            # احترافي ومتجاوب' — swapped word order missed existing
            # 'تصميم وتطوير موقع' core (exact collocation reversed).
            "تطوير وتصميم موقع": 7,
            # 2026-10-08 run-4 audit: rowid 11186 360° virtual-tour website
            # (تجوال افتراضي / جولة افتراضية) missed frontend.
            "تجوال افتراضي": 7,
            "جولة افتراضية": 7,
            "تطوير مواقع": 6,
            # Arabic singular 'develop a website' (2026-09-13 run 1): the
            # plural-only 'تطوير مواقع' cannot match 'تطوير موقع'. run-1
            # siblings 18897/18903 'تطوير موقع ويب' (both rejected; 18903
            # scoped to website development) now route to frontend.
            "تطوير موقع": 7,
            # 2026-10-08 run-4 audit: rowid 11270 frontend UI refinement
            # (تحسين واجهة/تحسين الواجهة) and rowid 11300 (نسخة طبق الأصل
            # من موقع) missed frontend for lack of collocation.
            "تحسين الواجهة": 7,
            "تحسين واجهة": 6,
            "نسخة طبق الأصل": 7,
            "تصميم مواقع": 6,
            "مطور مواقع": 6,
            # Arabic 'website designer' (2026-09-13 run 1): singular
            # 'مصمم مواقع' was uncovered -> run-1 siblings 18575/18577
            # 'مصمم مواقع لتجديد موقع' (website renewal) silently rejected.
            "مصمم مواقع": 6,
            "web developer": 7,
            "web development": 7,
            "web designer": 6,
            "web design": 6,
            "website development": 7,
            # Run 7 (2026-10-12): rowid 15161 'Professional Business Website
            # for Ball Electronics' (freelance website developer required ...
            # design a modern professional and responsive website) was an FN.
            # The noun 'website developer' and the adjective 'responsive
            # website' were uncovered. Both are unambiguous frontend build
            # context; the window screen shows each adds no correct-reject
            # exposure (14994 stays hard-rejected on WordPress/SEO).
            "website developer": 7,
            "responsive website": 6,
            # Run 7 (2026-10-12): rowid 15239 'ELD Tech Website & Portfolio
            # Development' ("create tech company website portfolio") matched
            # nothing; the swapped-order collocation 'website portfolio' was
            # uncovered. Window screen: only 15239 hits it.
            "website portfolio": 6,
            "website design": 6,
            "website build": 6,
            "website redesign": 7,
            # Explicit English build verbs (2026-09-13 run 2): rowid 19051
            # 'Sport-Specific Sole-Changing Shoe Website' (build a product
            # marketing website) rejected No-Matching-Keywords -- 'website'
            # alone and 'create a website' were both uncovered. These are
            # unambiguous build-intent phrases.
            "create a website": 6,
            "creating a website": 6,
            "build a website": 7,
            "building a website": 7,
            # 2026-10-08 run-4 audit: un-collocated build intents missed
            # frontend: 11566 'Need to create website', 11760 TXT novel
            # editing 'web tool', 12017 German 'Webseite', 11587 Spanish
            # 'aplicación web', 11182 Joomla site build.
            "create website": 6,
            "web tool": 6,
            "webseite": 6,
            "aplicacion web": 7,
            "aplicación web": 7,
            "joomla": 6,
            # Changes/functionality work on an EXISTING site (2026-10-05 run 3,
            # rowid 11049 'Website Functionality & Text Enhancements' -- fn_det).
            # 11049 and 11065 are the same posting by the same client; 11065
            # matched 'website development'/'web design' and was delivered,
            # 11049 used different wording for identical work and matched
            # nothing at all -> 'insufficient_signal'. These two collocations
            # cover that wording gap. Window screen at word boundary: each
            # hits exactly 2 of 242 jobs -- 11049 and 11065 -- so there is no
            # correct-reject exposure. Bare 'existing website' was deliberately
            # NOT added: it also hits 11109 and is far more likely to appear in
            # content/SEO work, which is out of scope per policy 2.
            "improve my existing website": 7,
            "website functionality": 6,
            "make a website": 6,
            # Indonesian info-platform build (2026-09-13 run 2): rowid 18999
            # 'Proyek Informasi 10jt' (custom info-platform build: content
            # structure, tagging, search, responsive UI, first functional
            # version + install docs) rejected No-Matching-Keywords -- an
            # Indonesian-language vocabulary gap. Build-intent Indonesian
            # phrases.
            "platform digital": 6,
            "membuat platform": 6,
            "implementasi versi pertama": 6,
            "dokumentasi instalasi": 4,
            "landing page": 6,
            # Page-build class (2026-09-04 run 34): adding styled
            # standalone pages to an existing site. freelancer:40690409
            # 'Contact & Waitlist Pages Build' was arbitration-none
            # because frontend was never offered as a candidate -- only
            # backend (a lone 'back-end script' mention) was. Title
            # 'Waitlist Pages' matches the plural form directly.
            "contact page": 6,
            "contact us page": 6,
            "waitlist page": 6,
            "waitlist pages": 6,
            # Arabic: "landing page".
            "صفحة هبوط": 6,
            # Arabic plural "landing pages" (2026-08-31 run 28): Salla
            # landing-page BUILD class. mostaql:1273301 'انشاء صفحات هبوط
            # على سلة' + 46244 'إنشاء 5 صفحات هبوط احترافية على منصة سلة
            # لحملات إعلانية' - genuine landing-page builds, both silently
            # rejected (plural form uncovered; صففة singular core can't
            # match). Sibling of singular صفحة هبوط (6). CRO/store-optimizer
            # gigs (1270931/46590) already handled deterministically.
            "صفحات هبوط": 6,
            # Exam/testing platform builds (English).
            "exam platform": 6,
            "web app": 6,
            "webapp": 6,
            # Arabic e-learning-platform build family (2026-08-30 run 24).
            # PROMOTED supporting->core: supporting tier never reached the
            # 12-weight arbitration bar, so mostaql:1272797 'منصة تعليمية
            # لشراء كورسات' (videos/live-stream/teacher-student/e-payment,
            # deploy-ready) and 30 corpus siblings (UI/UX builds, backend
            # rebuilds, full-stack platforms) were silently rejected.
            # As CORE in BOTH frontend and backend, any mention produces
            # two direct matches -> needs_gemini -> LLM arbitration, which
            # lands platform builds on full_stack/backend/frontend instead
            # of a wrong lone direct notify. 'منصت' is the common 'ت' typo;
            # V-l-prefixed forms (لمنصة تعليمية) break \b word boundaries
            # after normalize (ل attaches to منصة), so they need their own
            # entries (r3177 UI/UX لمنصة تعليمية title class).
            "منصة تعليمية": 8,
            "منصت تعليمية": 8,
            "لمنصة تعليمية": 8,
            "لمنصت تعليمية": 8,
            # Generic Arabic web-platform build (2026-09-03 run 32). 12804
            # 'منصة ويب للاشتراكات الشهرية' + 13035 'تطوير منصة ويب لتصميم
            # خطط السفر' rejected - complete platform builds (payment+
            # reports; admin dashboard+DB+maps) lost to insufficient_signal
            # because 'منصة' bare is NOISE and 'تطوير منصة' is a data_analysis
            # negative. Mirrors منصة تعليمية: CORE here (and in backend) so
            # 'منصة ويب' produces two direct matches -> needs_gemini ->
            # full_stack via arbitration. Deliberately the concrete
            # 'منصة ويب' phrase, NOT bare منصة (high collateral).
            "منصة ويب": 8,
            "منصت ويب": 8,
            # Arabic 'electronic platform' (2026-09-13 run 2): rowid 19145
            # 'بناء منصة إلكترونية خاصة لمكتب تصميم داخلي' (interior-design
            # office platform: services, portfolio, contract e-signing,
            # payments) rejected No-Matching-Keywords -- منصة ويب can't match
            # منصة إلكترونية. Same CORE-in-frontend-and-backend pattern:
            # two direct matches -> needs_gemini -> full_stack arbitration.
            "منصة إلكترونية": 8,
            "منصه الكترونيه": 8,
            "منصة الكترونية": 8,
            # Arabic 'web app' (2026-09-13 run 1): sibling pair 18596/18600
            # 'تطبيق ويب لإدارة الاشتراكات الشهرية لمطعم' (subscription
            # SaaS web app) only reached mobile_app supporting (8 < 12) and
            # rejected. Mirrors منصة ويب: CORE here AND in backend so a web
            # app produces two direct matches -> needs_gemini -> full_stack.
            "تطبيق ويب": 6,
            # Arabic 'meetings site' (2026-09-13 run 1): sibling pair
            # 18918/18922 'موقع اجتماعات' (event/meetings platform build)
            # had ZERO vocabulary coverage -> silent reject. CORE here AND
            # in backend -> ambiguity -> full_stack arbitration.
            "موقع اجتماعات": 7,
            # Arabic streaming-site / admin-system builds (2026-09-24 run 1
            # gate review). Five Arabic deterministic FNs had ZERO frontend
            # vocabulary: 4095 (Netflix/OSN-style streaming site
            # 'موقع أفلام ومسلسلات'), 4196 (Umrah-agency admin system,
            # 'لوحة التحكم الرئيسية Dashboard'), 4843 ('سيستم ادارة متجر'),
            # 4848 ('سيستم ادارة بنك'), 5075 (full platform + payment
            # gateways + domain hookup). All rejected insufficient_signal
            # without reaching the LLM. Collocations only -- bare نظام/موقع/
            # منصة/متجر stay in NOISE_KEYWORDS. 'نظام ادارة'/'سيستم ادارة'
            # mirrored CORE here AND in backend (منصة ويب pattern) so the
            # admin-system class produces two direct matches ->
            # needs_gemini -> full_stack arbitration. Streaming collocation
            # is lone-core (arbitrates) unless read directly.
            "نظام ادارة": 7,
            "سيستم ادارة": 7,
            "افلام ومسلسلات": 6,
            "منصة كاملة": 7,
            "منصه كامله": 7,
            # Arabic 'portfolio site' build (2026-10-20 run 12): rowid 19576
            # 'مطلوب مطور ويب لإنشاء بورتفوليو ...' (build a professional
            # portfolio site from a CV) rejected No-Matching-Keywords.
            # 'بورتفوليو' is a data_analysis supporting NEGATIVE, so this
            # positive produces a mixed signal -> needs_gemini -> arbitration
            # rather than a lone direct notify. Window hits: 19576 + sibling
            # 19579 (both rejected); no accepted collateral.
            "بورتفوليو": 6,
            # Arabic 'smart video-meetings platform' build (2026-10-20 run 12):
            # rowid 19803 'تطوير منصة اجتماعات مرئية ذكية شبيهة بـ Zoom'
            # rejected insufficient_signal. Mirrors backend 'موقع اجتماعات'
            # (CORE in both) so the build reaches full_stack arbitration.
            "اجتماعات مرئية": 7,
            # English UI 'Hero Banner' redesign inside an existing app
            # (2026-10-20 run 12): rowid 19917/19924 'برمجة وتصميم واجهة Hero
            # Banner' rejected No-Matching-Keywords. Exact phrase is
            # word-boundary exclusive (2 window hits, both the FN pair);
            # bare 'hero' kept OUT (8 hits, mostly marketing/landing copy).
            "hero banner": 6,
            # Indonesian 'sales-improvement web/app build' (2026-10-20 run 12):
            # rowid 19710 'Pengembangan Aplikasi Peningkat Penjualan' rejected
            # insufficient_signal (body: catalog/cart/checkout/dashboard build).
            # 'meningkatkan penjualan' is word-boundary exclusive (1 window hit
            # = 19710); no accepted collateral.
            "meningkatkan penjualan": 7,
            "web site": 6,
            "موقع ويب": 7,
            "موقع بسيط": 6,
            "graphic design portfolio": 7,
            "opencart": 7,
            "online marketplace": 7,
            "crypto exchange": 7,
            "replit": 7,
        },
        "supporting": {
            # Store mention alone is not web-dev evidence (customer service,
            # store management, product-entry gigs all name their store).
            "متجر إلكتروني": 4,
            # Salla platform names demoted core->supporting: marketing/
            # management/CRO hybrids (إدارة متجر سلة, تحسين معدل التحويل)
            # were direct-selecting on the platform name alone.
            "منصة سلة": 4,
            "متجر سلة": 4,
            # Plural/definite forms missed by the singular bigrams
            # (تصميم وتطوير المتاجر الإلكترونية في سلة, rowid 6067 class).
            "متاجر الكترونيه": 5,
            # Bare Salla platform token: 69 corpus hits dominated by the
            # Silla store design/build/management class that was silently
            # rejected for lack of vocabulary (8087 store UI redesign).
            "سله": 4,
            "e-commerce": 4,
            "ecommerce": 4,
            # Arabic e-learning/training platform builds (منصة تعليمية family);
            # supporting-only so content/QA gigs stay below the arbitration bar.
            "منصة تدريب": 6,
            # English LMS/exam-platform build vocabulary (supporting tier:
            # course-content gigs also use these words).
            "لms": 4,
            "الداش بورد": 6,
            "سيستم لوحة تحكم": 6,
            "اللوحة الرئيسية": 5,
            "لوحة تحكم": 4,
            "لوحه تحكم": 4,
            "learning platform": 4,
            "e-learning": 4,
            "elearning": 4,
            "theme": 3,
            "plugin": 3,
            "template": 3,
            "custom theme": 4,
            "custom plugin": 4,
            # Goal A lone-core supporting (2026-09-24 Goal-A audit):
            # delivery-identical website-build reroutes that were lone-core
            # needs_gemini (< 5 supporting) despite wholly-frontend
            # deliverables. Each phrase is word-boundary exclusive to its
            # target across the window and DB-accepted populations; zero
            # delivery collateral in replay.
            "publishing articles": 5,              # 4850 blog website
            "testimonials page": 5,                # 5151 service website
            "stripe payment integration": 5,       # 5164 stripe class (target itself stays blocked: backend 'stripe' title core)
            "customer facing websites": 5,         # 5258 website changes
            "article section": 2,                  # 5302 healthcare site (supp theme 3 -> 5)
            # Goal A 6G lone-core supporting (2026-09-25 run 2): LLM-accepted
            # lone-core jobs whose whole deliverable is frontend but which had
            # ZERO supporting weight, so every new posting burned a Gemini
            # arbitration call. Supporting-only so the delivered category is
            # unchanged; each phrase word-boundary-exclusive to its target
            # across the full DB-accepted population, zero delivery collateral
            # in per-phrase flip replay.
            "تركيبه على استضافة": 5,               # 5618 Arabic install-on-hosting (script edit + deploy + SEO articles)
            "typing test": 5,                     # 5733 online interactive typing-test tool
        },
    },

    "languages": {
        "core": {
            "html": 7,
            "css": 7,
            "javascript": 7,
            "typescript": 7,
        },
        "supporting": {
            "jsx": 3,
            "tsx": 3,
            "es6": 3,
            "es2015": 3,
            "web components": 3,
            "shadow dom": 3,
        },
    },

    # QA-tool names are deliberately absent from core: in production they
    # mark scraping/automation gigs, not frontend builds.
    "testing": {
        "core": {},
        "supporting": {
            "jest": 3,
            "unit test": 3,
            "integration test": 3,
            "e2e": 3,
            "end to end": 3,
            "testing library": 3,
        },
    },

    # Conversion elements: the on-page form/subscription widgets a client
    # asks for by name (2026-10-22 run 13 fn_deterministic recovery,
    # rowid 20313 'Lead-Generating Fractional CFO Website'). The job was
    # rejected title_core_negative_no_body_positive: the lead-generation
    # wording in the title hit the marketing core negative in every
    # profile and NO profile had a body core positive, so the whole
    # marketing-ish landing-page class stayed undeliverable.
    #
    # A newsletter sign-up form is a page deliverable, not marketing
    # operations: the four marketing CORE negatives below ('lead
    # generation'/'lead gen'/'google ads'/'facebook ads') still keep the
    # ad-campaign gigs out, and a marketing-brief job that only *asks*
    # for a newsletter widget lands on the page-build side.
    #
    # Corpus (subset of 587 phrase-affected jobs): 'newsletter sign up'
    # 9 jobs, 'newsletter signup' 19, 'newsletter subscription' 5. All
    # of them are website-build gigs; the single reviewed miss is 20313.
    "conversion_elements": {
        "core": {
            "newsletter sign up": 7,
            "newsletter signup": 7,
            "newsletter subscription": 6,
        },
        "supporting": {},
    },

    # User-facing status/readout features (2026-10-22 run 13
    # fn_deterministic recovery, rowid 20621 'Crypto Token Review
    # Portal' -- 'Status tracking so the user can see whether their
    # request is Under Review or Report Ready'). The portal brief was
    # rejected insufficient_signal in every profile: it names no
    # platform, framework or CMS, only the page features it must have.
    #
    # 'status tracking' is a front-end readout (a page/section that shows
    # the current state of a submission), so it belongs here. Corpus:
    # 2 jobs -- 20621 and freelancer:40722887, which the LLM already
    # delivered as frontend, so the claim here matches the reviewed
    # outcome instead of changing it.
    "public_status_features": {
        "core": {
            "status tracking": 7,
        },
        "supporting": {},
    },
}


# Negative evidence: other software domains to avoid overlap.
NEGATIVE_KEYWORDS = {

    # Domain/hosting transfer & connection config gigs are platform
    # operations, not frontend builds.
    "site_config": {
        "core": {
            "نقل الدومين": 7,
        },
        "supporting": {},
    },

    # Build-fix/maintenance contracts are ongoing operations, not builds.
    # Negative cores, not hard rejects: a genuine rebuild that mentions
    # maintenance still reaches arbitration instead of being killed here.
    # Corpus (2026-08-28 audit): 40676226 'WordPress Speed & Weekly
    # Maintenance' was DETERMINISTICALLY NOTIFIED; 'wordpress maintenance'
    # 8 hits / 0 accepted; 'website maintenance' 17 hits with 2 accepted
    # direct notifies (40675755 3-Month maintenance, 40672242 migration).
    "maintenance": {
        "core": {
            "wordpress maintenance": 8,
            "website maintenance": 8,
            "site maintenance": 8,
            "weekly maintenance": 8,
        },
        "supporting": {},
    },

    # Hosting/domain-transfer gigs are platform operations, not builds.
    # Corpus: 'نقل موقع' 7 hits/3 accepted -- two WordPress-transfer FPs
    # (40675962 in window guard-caught, 40673971) direct-selected via the
    # wordpress core positive (نقل مواقع absent from vocab).
    "site_transfer": {
        "core": {
            "نقل موقع": 8,
            "نقل موقعين": 8,
            "نقل مواقع": 8,
        },
        "supporting": {},
    },

    "backend": {
        "core": {
            "laravel": 8,
            "django": 7,
            "flask": 6,
            "fastapi": 6,
            "spring boot": 8,
            "spring": 7,
            ".net": 7,
            "asp.net": 7,
            "nodejs": 7,
            "node.js": 7,
            "express": 6,
            "nestjs": 7,
            "ruby on rails": 7,
            "ruby": 5,
            "golang": 4,
            "rust": 4,
            "rest api": 6,
            "restful": 6,
            "graphql": 5,
            "grpc": 5,
            "microservice": 6,
            "microservices": 6,
            "api development": 6,
            "api integration": 5,
            "backend": 7,
            "back-end": 7,
            "server side": 6,
        },
        "supporting": {
            "postgresql": 3,
            "mysql": 3,
            "mongodb": 3,
            "redis": 3,
            "elasticsearch": 3,
            "authentication": 2,
            "authorization": 2,
            "oauth": 2,
            "jwt": 2,
            "database design": 3,
            "database schema": 3,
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
            "تطوير لعبة": 7,
            "بناء لعبة": 7,
            "انشاء لعبة": 7,
            "مبرمج ألعاب": 7,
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
    "data_entry": {
        "core": {
            "إدخال بيانات": 6,
            "ادخال بيانات": 6,
            "وإدخال بيانات": 6,
            "بإدخال بيانات": 6,
            "لإدخال بيانات": 6,
            "data entry": 6,
        },
        "supporting": {},
    },
    # Website duplication + rebranding reskins (2026-10-08 run-4 audit,
    # rowid 11383 'Site Duplication and Rebranding' — WordPress rebuild of
    # an existing brand site) are not new builds; the negative routes them
    # to arbitration, where the llm/guard reject clone/rebrand reskins.
    "clone_rebrand": {
        "core": {
            "rebranding": 7,
            "rebrand": 6,
        },
        "supporting": {},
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
            "media buyer": 8,
            "performance marketer": 8,
            "meta ads expert": 8,
            "meta ads specialist": 8,
            "meta ads manager": 8,
            "ads management": 7,
        },
        "supporting": {},
    },

    # Non-dev role/ops gigs that leak through generic web-platform signals.
    "non_dev_roles": {
        "core": {
            "interview communication role": 8,
            "store administrator": 8,
            "shopify store manager": 8,
            "appointment setter": 8,
            "cold caller": 8,
            "cold calling": 7,
            "bookkeeper": 8,
            "xero bookkeeper": 8,
            "quickbooks bookkeeper": 8,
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
    # Data-entry/illustrator TOKENS are intentionally NOT hard-rejected
    # here: platform builds that enumerate their target users list them
    # (freelancer:40676186 "Perancangan Aplikasi Freelancer" listed Data
    # Entry/Illustrator as user roles and every category hard-rejected,
    # blocking arbitration for a genuine Flutter/React+Laravel build).
    # Data-entry gigs still fall to the data_entry negative core or
    # insufficient_signal; graphic-design gigs reject in data_analysis.
    # Hacked-site restore / account-recovery gigs are maintenance, not builds.
    "hacked",
    # PCB/hardware engineering misfires fire frontend tech-stack cores.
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
    "photoshop",
    "video editing",
    "motion graphics",
    "backlink",
    "backlinks",
    "link building",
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
    # 'zid'/'زد' removed from hard-reject (2026-08-29 audit): it is a
    # common Arabic verb (increase) and the Zid SaaS marketplace name
    # ("سلة او زد"); run 14's "0 accepted" no longer holds -- it was
    # title-killing legit builds like rowid 10758 (WhatsApp AI-bot +
    # CRM, frontend hard-reject via 'سلة او زد').
    # 'digital marketing' is NOT hard-rejected here (2026-08-28 audit):
    # the phrase follows the same enumeration-misfire pattern as data
    # entry/illustrator (freelancer:40676186 platform build rejected when
    # target-user types were listed). The marketing NEGATIVE core already
    # rejects pure-marketing work; mixing with build vocab correctly routes
    # to arbitration instead of a blind hard kill.
    # Hardware/IoT/firmware manufacturing is out of scope (same rationale
    # as mobile_app).  Rowid 13128 reached frontend via guard; hard-rejecting
    # at keyword layer avoids wasting Gemini API calls.
    "wearable electronics", "embedded firmware",
    # Arbitration-none sweep (2026-09 run-c audit): deterministic rejects for
    # the 53 single-arb none jobs. Validated via clear_keyword_profile_cache
    # replay over DB-accepted + window-accepted + 5 flip-risk rows: 0 flips,
    # no change to flip-risk 3810/3912/3969/4184/4387 (still arbitration).
    "shopify consent", "gtm setup", "x-band",
    "single executable", "compile source", "manual website",
    "wordpress security audit", "wordpress malware", "wordpress hacked",
    "wordpress firewall", "حملة تسويقية", "factledger", "meta tiktok",
    "usdt flash", "trc20 flash", "flash engine", "flash window",
    "spoof resistant", "programmed reversal", "flashed amount",
    "hyip", "hyiplab", "high yield investment",
    "high yield investment website", "high yield investment program",
    "high yield investment plan",
    # Self-promotion / "my portfolio" phrases. Run 7 (2026-10-12): the
    # definite third-person "اعمال السابقة"/"أعمال السابقة" ("the previous
    # works") was REMOVED -- it fired on CLIENT postings that reference a
    # portfolio or ask for work samples (rowids 15122, 15317, 15321), while
    # the first-person "اعمالي السابقة" and "معرض اعمالي" still catch genuine
    # self-promo posts.
    "اليكم اخر ابداعات", "معرض اعمالي", "اعمالي السابقة", "نماذج اعمال",
    # 6N single-arb none -> deterministic reject (2026-09-25 run 2). A
    # meeting-host support role, an outlet brand supervisor posting, and a
    # Google Business Profile verification service -- none is a web build.
    # Screened at word boundary against all 2051 DB-accepted jobs: 0 hits.
    "zoom meeting technical coordinator",
    "outlet image management supervisor",
    "gmb verification",
    # fn_direct FP fix (2026-09-25 run 2, rowid 5562): a technical-recruiter /
    # hiring-consultant post. The deliverable is SELECTING a developer
    # (review applicants, conduct technical interviews, evaluate WordPress
    # skill, submit a cost report) -- "المطلوب هو اختيار المطور المناسب"
    # (what's required is choosing the right developer, not implementation).
    # The wordpress core (+ ووردبريس title cores) was firing it as
    # title_core_positive -> notify_directly frontend, i.e. a recruitment post
    # would be DELIVERED with no arbitration. This is the same employment/
    # recruitment class the 6N pass already hard-rejects.
    # Narrow-phrase choice (checked BEFORE adding, per the operator's
    # check-existing rule): the obvious generic recruitment words were REJECTED
    # by the 6N.2 accepted-collision screen -- 'توظيف' hits 4 accepted jobs
    # (313/1312/2998/5542) and 'توظيف مطور' hits 2 accepted (313/5542), so
    # hard-rejecting them would have created real FP collateral. The recruiter
    # -ACTIVITY phrase 'تقييم المطورين' ('evaluating the developers') is the
    # precise signal and screens clean: 0 accepted hits, and it appears in
    # exactly 1 job corpus-wide (rowid 5562 itself).
    # NOTE rowid 5542 is the IDENTICAL repost of this job and is already
    # ACCEPTED -- a pre-existing FP. It is deliberately NOT matched here
    # (it lacks this exact phrase) and NOT 'fixed', because downgrading an
    # already-accepted job is a recall, not a prevention, and the 6N/6G
    # collateral budget counts any accepted-job change. Flagged for separate
    # operator review.
    "تقييم المطورين",

    # Run-3 audit (2026-10-05). frontend had NO self-promotion hard rejects at
    # all, so a freelancer advertising their own product was deliverable here:
    # rowid 11160 'Next-Level E-Commerce Complete System' -- 'I am offering a
    # complete, production-ready full-stack e-commerce system ... suitable for
    # any brand, startup, or market worldwide' plus a WHAT'S INCLUDED feature
    # list. Acceptance policy 3: not a job at all. backend received the same
    # pair the same day; both are needed because a hard reject is evaluated
    # per-category against that category's own vocabulary.
    "i am offering a complete", "suitable for any brand",
    # Bookkeeping / accounting-operations SERVICE is not a web build
    # (rowid 11024, Arabic: Salla stores + Zoho Books chart of accounts).
    # Arabic collocation only; the same token was added to backend the same
    # day. Real Zoho API integration work remains a valid backend core
    # positive.
    "شجرة الحسابات",
    # Self-promotion / seller-pitch posts (2026-10-20 run 12, fp_delivered):
    # 19714 ('I can help you design...' pitch) and 19706 (BharatGram company
    # description, no request). Mirrored from backend; phrase screen 0
    # accepted collateral.
    "i can help you design", "my recommendation is to begin",
    # WordPress/Elementor maintenance + bug-fix FPs delivered frontend
    # (2026-10-20 run 12): 19659 ('Fix Embedded Quote Form' publish error),
    # 19698 ('Elementor Plugin Compatibility Fix'), 19806 ('WordPress Fixes
    # and Small Design Improvements' -- body: 'small maintenance task, not a
    # complete redesign'), 19910 (Arabic 'تسريع حل مشاكل موقع'). Fix-only
    # contracts and speed/maintenance tuning are excluded by policy 10.9. The
    # existing maintenance NEGATIVES are supporting-weight and under-fired;
    # these exact phrase cores bite. Phrase screen: each hits exactly its 1
    # target window job (elementor plugin hits 19659+19698, both FPs);
    # 0 accepted collateral. Genuine Elementor/WordPress BUILDS that name the
    # platform in a build context are not caught (these are 'fix'/'maintenance'
    # collocations, not the platform name alone).
    # 'compatibility fix' REMOVED run 12 (collateral on backend 19475:
    # '...security and compatibility fix critical issues...'); the exact
    # WordPress case (19698) is still caught by 'plugin compatibility'.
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
    "login", "signup", "session",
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
