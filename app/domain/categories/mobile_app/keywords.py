# Mobile App Development category — tiered classifier vocabulary
#
# Core keywords are strong standalone evidence; supporting keywords require
# aggregation. NOISE_KEYWORDS are excluded from scoring entirely.

# Positive evidence: Mobile App Development / iOS / Android / Cross-platform.
POSITIVE_KEYWORDS = {

    "frameworks": {
        "core": {
            "flutter": 9,
            "dart": 8,
            "react native": 9,
            "swift": 8,
            "swiftui": 8,
            "uikit": 7,
            "kotlin": 8,
            "jetpack compose": 8,
            "ionic": 7,
            "capacitor": 7,
            "cordova": 7,
            "xamarin": 7,
            "maui": 7,
            ".net maui": 7,
        },
        "supporting": {
            "cross-platform": 4,
            "cross platform": 4,
            "hybrid app": 4,
            "native app": 4,
        },
    },

    "platforms": {
        "core": {
            "android": 7,
            "android studio": 8,
            "ios": 7,
            "iphone": 6,
            "ipad": 6,
            # Arabic iPhone forms (2026-08-28 FN recovery): nafezly:54135
            # 'مقاسات التطبيق' -- iPhone app spacing/size adaptation across
            # all devices -- matched only غضف weak 'تطبيق' and was rejected.
            # 'ايفون' mirrors the English 'iphone'; device-variant phrases
            # cover 'كل اجهزه الايفون / جميع اجهزة الايفون'.
            "ايفون": 6,
            "اجهزه الايفون": 7,
            "اجهزة الايفون": 7,
            # Arabic 'فلاتر' = Flutter (2026-09-25 run 48 audit, fn recovery).
            # Rowid 5305/5313 'مبرمج تطبيقات فلاتر وداتا بيز للموبايل' was
            # deterministic-rejected (no Arabic Flutter vocabulary; English
            # 'flutter' present only). Arabic transliteration mirrors the
            # English 'flutter' in the app-build family, same class as the
            # ايفون/ios Arabic mirrors above.
            # Verified 2026-09-25 (diff review): recovers 457/458/5305/5313/
            # 3543 (genuine Flutter builds) and moves 3540 (accepted, genuine
            # Flutter mobile app) from arbitration to a correct deterministic
            # mobile_app notify.
            # WATCH ITEM - homonym: 'فلاتر' also spells the common Arabic word
            # for FILTERS. Screened the whole corpus: the only filters-sense
            # job (709, real-estate 'smart filters') stays at needs_arbitration
            # both with and without this phrase, so it is NOT wrongly
            # delivered. No accepted job flips to a wrong delivery. Re-check
            # this if a filters-sense job is ever delivered as mobile_app.
            "فلاتر": 8,
            "xcode": 8,
            "playstore": 7,
            "play store": 7,
            "app store": 7,
            "google play": 6,
            "apple developer": 7,
            "developer account": 6,
        },
        "supporting": {
            "mobile": 3,
            "smartphone": 3,
            "tablet": 3,
            "phone": 2,
        },
    },

    "app_types": {
        "core": {
            "mobile app": 8,
            "mobile application": 8,
            "android app": 8,
            "ios app": 8,
            "iphone app": 8,
            "ipad app": 7,
            "تطبيق جوال": 8,
            "تطبيق موبايل": 8,
            "تطبيق اندرويد": 8,
            "تطبيق أندرويد": 8,
            "تطبيق ايفون": 8,
            "تطبيق ios": 8,
            "تطبيق iphone": 7,
            # Arabic transliterations of "App Store" / store names
            # (publishing gigs). Corpus evidence: نشر تطبيق على ابل ستور,
            # رفع تطبيق على متجر أبل, رف تطبيق طبي (متجر بلي).
            "ابلستور": 8,
            "ابل ستور": 8,
            "اب ستور": 8,
            "متجر أبل": 8,
            "متجر بلي": 8,
            # Generic Arabic phrase for "a mobile/web application" --
            # corpus: انشاء وبرمجة تطبيق للعقود, تطبيق إلكتروني خياطة.
            "تطبيق إلكتروني": 8,
            # Arabic build-intent collocations (2026-08-24 audit). Corpus:
            # 'تطوير تطبيق' 21/21 genuine app builds (7049/7257/7568 accepted,
            # older rows silently rejected by vocabulary poverty);
            # 'انشاء تطبيق' 16 matches all builds (NFC reader gig accepted);
            # 'تصميم تطبيق' / 'برمجة تطبيق' same family;
            # 'تطبيق هاتف' 8 matches all app/system builds (7940+7960
            # video-call client app missed pair); 'تطبيق بث' live-streaming
            # apps (7934+7936 missed pair).
            "تطوير تطبيق": 8,
            "انشاء تطبيق": 8,
            "تصميم تطبيق": 7,
            "برمجة تطبيق": 7,
            "تطبيق هاتف": 7,
            "تطبيق بث": 7,
            "بناء تطبيق": 7,
            "لبناء تطبيق": 7,
            "بناء تطبيقات": 7,
            # Voice-chat / voice-room social apps.
            "تواصل صوتي": 8,
            "غرف صوتية": 7,
            "دردشة صوتية": 7,
            # Text chat-app builds (2026-08-29 audit): Arabic "group chat
            # app" class. Corpus: 'تطبيق دردشة' 3 hits all mobile chat
            # apps (9113, 9838 accepted); 'دردشة جماعية' 1 hit (the
            # recovered job). Extends the voice-chat family to text chat.
            "تطبيق دردشة": 8,
            "دردشة جماعية": 7,
            # 2026-10-08 run-4 audit: 11279 Free Fire top-up / 11954 Free
            # Fire wallet-integration app (Indonesian game-app class), 11724
            # Indonesian 'aplikasi obrolan' private-chat app.
            "free fire": 7,
            "aplikasi obrolan": 7,
            "chat pribadi": 7,
            # Arabic transliteration "mobile application" (2026-08-31):
            # mostaql:1273183 'تصميم واجهة موبايل ابلكيشن لمشاركة وتأجير
            # السيارات' (XRide car-sharing app) was rejected for missing
            # vocabulary; 1 hit, 0 accepted, 0 innocent collateral.
            "موبايل ابلكيشن": 8,
            # Arabic "educational app" build class (2026-08-31):
            # nafezly:54310/35488 'تطبيق لتعليم التاريخ العسكري' —
            # futuristic Arabic history app (sections, search, cards,
            # responsive, Arabic UI) — genuine mobile app build rejected
            # by education negative. 'تطبيق لتعليم': 2 hits, both FNs.
            # 'تطبيق تعليمي': 5 hits, 2 accepted (9028/9634 mobile_app),
            # 3 rejected including genuine build 11283 PWA app.
            "تطبيق لتعليم": 7,
            "تطبيق تعليمي": 7,
            # Arabic game/top-up-store app class (2026-09-24 run 1 gate
            # review): 4490 'متجر MOON لشحن انواع البرامج -- موقع شحن
            # تطبيقات والعاب اندريد او تطبيق شحن' (mobile top-up / in-app
            # purchase store) rejected insufficient_signal with ZERO Arabic
            # app vocabulary beyond generic تطبيق. Collocations only;
            # 'متجر'/'تطبيق' bare stay unscored/supporting-2.
            "تطبيق شحن": 7,
            "شحن تطبيقات": 6,
            "شحن العاب": 6,
            "شحن الالعاب": 6,
            "متجر شحن": 6,
            "شحن بلايستيشن": 6,
            "شحن بليستيشن": 6,
            "شحن فيفا": 5,
            "شحن يوتيوب": 5,
            "تطبيق خاص": 7,
            "تطبيق سيارات": 7,
            "تطبيق لبيع": 7,
            "تصميم تطبيقات": 7,
            },
        "supporting": {
            "app development": 4,
            "app developer": 4,
            "تطبيق": 2,
            "تطبيقات": 2,
            # Arabic transliteration "application" (2026-08-31):
            # companion to "موبايل ابلكيشن" core; supporting-only so
            # context-dependent, not strong standalone signal.
            "ابلكيشن": 4,
            # Arabic web-app collocation (2026-08-26 audit): not in app_types
            # core; genuine mobile/web hybrid builds.
            "تطبيق ويب": 6,
            # UI layout-adaptation phrasing (2026-08-28 FN recovery):
            # 'تعديل المساحات والاحجام / تعديل الشاشات' in nafezly:54135
            # corroborate the iPhone-app core matched in the same posting
            # (satisfies the lone-core supporting-weight requirement).
            "تطبيق للايفون": 6,
            "تعديل المساحات والاحجام": 4,
            "تعديل الشاشات": 4,
        },
    },

    "mobile_specific": {
        "core": {
            "firebase": 7,
            "supabase": 6,
            "push notification": 7,
            "in-app purchase": 7,
            "app monetization": 6,
            "admob": 7,
            "ads integration": 5,
            "gps": 4,
            "location services": 5,
            "biometric": 5,
            "face id": 5,
            "touch id": 5,
            "fingerprint": 4,
            "offline storage": 5,
            "local database": 4,
            "core data": 6,
            "shared preferences": 4,
        },
        "supporting": {
            "subscription": 3,
            "notifications": 3,
            "sqlite": 3,
            "camera": 3,
            "splash screen": 3,
            "onboarding": 3,
            "deep linking": 4,
            "app links": 3,
            "universal links": 4,
            "app lifecycle": 3,
            "background sync": 4,
            "battery optimization": 3,
            "performance optimization": 3,
            "crashlytics": 4,
            "analytics": 2,
            "app store optimization": 4,
            "aso": 4,
            # Goal A lone-core supporting (2026-09-24 Goal-A audit):
            # 5211 Bengali 'Android-controlled robotic arm' was lone-core
            # gps needs_gemini (< 5 supporting) despite a wholly mobile-app
            # deliverable (Android Studio app controlling the arm via
            # Bluetooth). Word-boundary exclusive across the window and
            # DB-accepted populations; zero delivery collateral in replay.
            "internet of things": 5,          # 5211 robotic arm (mobile + IoT)
        },
    },
}


# Negative evidence: other software domains to avoid overlap.
NEGATIVE_KEYWORDS = {

    # Voice-chat / social-economy class routing (2026-10-08 run-4 audit,
    # rowid 12346): live voice-chat clients with paid coins/gifts/wallet
    # monetization must reach arbitration and be REJECTED under
    # LOKI_ACCEPTANCE_POLICY §10.6 (dating-adjacent paid chat). Positive
    # 'دردشة صوتية' still serves genuine voice-room builds; this negative
    # flips monetized social-chat posts to mixed_core_signals.
    "voice_chat_economy": {
        "core": {
            "غرف دردشة": 8,
        },
        "supporting": {},
    },

    # UI/UX-only design engagements (2026-10-08 run-4 audit, rowid 11267
    # 'تصميم واجهات' with no development) — graphic/UI work, not app
    # builds; routes to arbitration where the llm rejects design-only.
    "design_only": {
        "core": {
            "تصميم واجهات": 8,
        },
        "supporting": {},
    },

    # App-store review/rating manipulation gigs (buying reviews and
    # ratings) -- not development work. Kept as a negative core rather
    # than hard reject so a genuine build that legitimately mentions a
    # reviews feature still reaches arbitration instead of dying here.
    "aso_reviews": {
        "core": {
            "مراجعات وتقييمات": 8,
        },
        "supporting": {},
    },

    "security_testing": {
        "core": {
            "bug bounty": 14,
        },
        "supporting": {},
    },

# Developer-console account trading/transfer services, not app builds.
    "account_services": {
        "core": {
            "app transfer": 6,
            # Account opening is administration, not application development.
            # Arabic forms are deliberately narrow: two delivered FPs
            # (mostaql:1273314 in run 28 and 1273337 in run 29) show that
            # Apple/App Store platform positives otherwise notify directly.
            # Mixed signals route these jobs to arbitration rather than
            # hard-rejecting genuine deployment or release-engineering work.
            "فتح حساب ابل ستور": 8,
            "فتح حساب في apple developer": 8,
        },
        "supporting": {},
    },

    # App-store publishing/maintenance operations, not app builds
    # (2026-09-04 run 34). mostaql:1274541 (rowid 13471) 'نشر تطبيق Marché
    # على Apple App Store وGoogle Play' -- D-U-N-S extraction, company
    # developer-account creation, build upload, store-review follow-up,
    # no engineering -- was keyword_direct NOTIFIED (app store/google play
    # positives) and DELIVERED despite the mobile Guard prompt already
    # rejecting account admin. Guard prompt is not editable, so the
    # classifier now routes pure publishing/account-ops to arbitration via
    # this negative core: title 'نشر تطبيق' + google play/app store =
    # mixed_core_signals -> needs_gemini -> LLM arbitration, whose context
    # explicitly rejects store-publishing/account administration without
    # development. Follows the run-22 (mostaql:1272649 app-store
    # publishing) and run-28/29 (developer-account opening) FP lineage.
    "store_publishing": {
        "core": {
            "نشر تطبيق": 8,
            "نشر التطبيق": 8,
            "نشر تطبيقات": 8,
            "رفع التطبيق": 8,
            "رفع تطبيق": 8,
            "d-u-n-s": 8,
            "استخراج d-u-n-s": 8,
            "حسابات المطور": 8,
            "متابعة مراجعة": 8,
            "publish the app": 8,
            "publishing the app": 8,
            "app publishing": 8,
            "app store submission": 8,
            "submit the app": 8,
            "submit the application": 8,
            # English store-upload engagement class (2026-09-13 run 1):
            # 18574 'App Store Upload Specialist' DELIVERED as mobile
            # notify_directly -- pure store-upload/listing work, no
            # engineering. Title 'app store upload specialist' now reads
            # app-store positive + these negatives -> mixed_core_signals
            # -> needs_gemini -> LLM arbitration rejects the publishing
            # scope. Mirrors the existing Arabic نشر تطبيق family.
            "app store upload": 8,
            "upload process": 6,
            "upload specialist": 6,
            # App Store Connect / Google Play Console publishing ops
            # (2026-09-13 run 2). rowid 19031 'App Store & Play Submission'
            # delivered notify_directly: .ipa/.apk already built, accounts
            # active -- pure listing/privacy/age-rating/certification/
            # reviewer-question work. 'app store submission' couldn't match
            # 'App Store & Play Submission' (interleaved '&'). Surgical
            # console names + standalone submission phrases route to
            # arbitration; the mobile guard still approves build+release jobs.
            "app store connect": 8,
            # 2026-10-08 run-4 audit, rowid 11211: '6amMart IOS Configuration
            # and Submission for Flutter Apps' — configuration + account
            # admin with an app-store verb, no development — reached
            # arbitration and the LLM accepted. Explicit collocation tips
            # mixed_core_signals harder against it.
            "configuration and submission": 8,
            "store submission": 8,
            "google play console": 8,
            "store submission": 8,
            "play submission": 8,
        },
        "supporting": {},
    },

    # Phone-unlock / device-data-recovery gigs, not app builds. `unlock`
    # alone is NOT used: full-corpus scan shows ~14 genuine builds merely
    # mention it (game level unlocks, medical apps) and would wrongly
    # route to arbitration. `data recovery`/`forensics` target the class
    # surgically. Corpus (2026-08-28 run 20): the SAME 'Unlock Samsung
    # A35' posting split outcomes -- freelancer:40676863 rejected (gemini
    # none) while duplicate freelancer:40677010 was keyword_direct NOTIFIED
    # mobile_app on android/phone positives; historical FPs 40669950
    # (recover deleted texts, keyword_direct accepted) and 40670144 (phone
    # hacker, keyword_direct accepted) are the same class. Negatives force
    # placement to arbitration (mixed) instead of a wrong direct notify.
    "device_unlock": {
        "core": {
            "data recovery": 8,
            "forensics": 8,
        },
        "supporting": {},
    },

    # Paid participant/gig recording studies (not app development). These
    # gigs recruit people to record conversations/audio/videos for datasets
    # and leak via generic mobile/app/platform keywords.
    "recording_gigs": {
        "core": {
            "conversation recording": 8,
            "record natural conversations": 8,
            "audio recording study": 8,
            "audio recording project": 8,
            "voice recording project": 8,
            "conversation recording opportunity": 8,
            "recording opportunity": 6,
            "record conversations with a partner": 8,
            "record videos from your phone": 8,
            "video recording study": 8,
            "voice speakers needed": 8,
            "voice speaker needed": 8,
        },
        "supporting": {
            "paid conversation recording": 5,
            "recording project": 4,
            "needed to record videos": 5,
        },
    },

    # Hardware/mechanical product design that merely mentions an app.
    "hardware_design": {
        "core": {
            "cad": 8,
            "solidworks": 8,
            "feasibility study": 6,
            "feasibility": 5,
        },
        "supporting": {},
    },

    "beta_testing": {
        "core": {
            "beta testers": 7,
            "beta tester": 7,
            "closed beta": 7,
            "closed test": 7,
            "closed testing": 7,
            "app tester": 7,
            "mobile app tester": 7,
            "qa tester": 7,
            # Test-only engagements (2026-08-28 audit). Corpus + window:
            # 40676212 'Functional Testing for Vagaro Pro Application' and
            # mostaql:1272413 'إختبار تطبيق على هاتف الإيفون' were ACCEPTED
            # and NOTIFIED as mobile_app; 'app testing' 13 hits/3 accepted
            # (two direct NOTIFIED: 40667212, 40665366). Arabic form
            # normalizes from both اختبار/إختبار. Mixed with a mobile build
            # core these force arbitration instead of a wrong direct notify.
            "app testing": 8,
            "functional testing": 8,
            "user acceptance testing": 8,
            "اختبار تطبيق": 8,
            # Separator-surface forms (2026-08-28 run 20 audit):
            # mostaql:1272465 'عمل اختبار لتطبيق (iOS)' -- read the usage
            # guide, log defects with screenshots -- slipped past the
            # contiguous 'اختبار تطبيق' negative and was keyword_direct
            # NOTIFIED as mobile_app. The 'ل' breaks the boundary, so the
            # phrase never formed.
            "اختبار لتطبيق": 8,
            "اختبار للتطبيق": 8,
        },
        "supporting": {},
    },

    # App/ASO marketing gigs (2026-08-28 audit). Corpus: mostaql:1271628
    # 'إعلان ممول لتطبيق إدارة مالية' (paid ad campaign for an iPhone app,
    # $100 budget to boost downloads) is marketing, not development; the
    # Arabic iPhone vocabulary added for nafezly:54135 recovery would
    # otherwise surface it. Negative core forces reject when there is no
    # genuine build core, and arbitration when one is also present.
    "growth_marketing": {
        "core": {
            "حملة اعلانية": 8,
            "حملة تسويقية": 8,
            "اعلان ممول": 8,
            "زيادة تحميل التطبيق": 8,
            "زيادة التنزيلات": 8,
            "bring in more players": 8,
            "attract more players": 8,
            "promote my app": 6,
            "free fire players": 8,
            "join my paid matches": 7,
        },
        "supporting": {},
    },

    "desktop_os": {
        "core": {
            "native macos": 7,
            "native mac os": 7,
            "macos application": 7,
            "mac os application": 7,
        },
        "supporting": {},
    },

    "frontend": {
        "core": {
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

    "web": {
        "core": {
            "website": 6,
            "web development": 7,
            "web developer": 7,
            "web design": 6,
            "web app": 6,
            "web application": 6,
            "تطوير موقع": 6,
            "تطوير مواقع": 6,
            "مطور ويب": 6,
            "مطور مواقع": 6,
            "موقع إلكتروني": 6,
            "موقع الكتروني": 6,
        },
        "supporting": {
            "seo": 3,
            "search engine": 2,
            "domain": 2,
            "hosting": 2,
            "ssl": 2,
            "cms": 3,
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
    "copy_content": {
        # 2026-10-22 run 13 (fn_deterministic 20615 / 20664): the job TITLE
        # is the platform label "Copywriting" (freelancer.com project
        # category), while the body is a full mobile-app build brief
        # ("Pore jete" social app: React Native / Flutter / Swift / Kotlin,
        # iOS + Android, App Store + Google Play). A hard reject on the
        # bare word killed a genuine build; a NEGATIVE core keeps the
        # intent visible: copywriting is not app work. The title-only
        # mention leaves the body core positives clean (mobile app, react
        # native, flutter, swift, kotlin, ios, android, app store, google
        # play) so the job resolves to mobile_app, while a copywriting
        # gig still rejects on title_core_negative_no_body_positive.
        "core": {
            "copywriting": 7,
            "copy writer": 7,
            "copywriter": 7,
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
    "graphic design",
    "photoshop",
    "illustrator",
    "video editing",
    # Growth / ASO marketing on an ALREADY-LIVE app (2026-10-05 run 3,
    # rowid 11162 'Mobile App Sales Boost'). It reaches mobile_app on five
    # core positives ('mobile app', 'android app', 'ios', 'push notification',
    # 'firebase') but the deliverable is a funnel audit + A/B tests +
    # push-campaign calendar: acceptance policy 2 excludes analysing someone
    # else's existing software. Per the 'lead generation' / 'digital marketing'
    # notes above, only the unambiguous growth-analytics collocations are
    # hard-rejected -- mobile app development that merely mentions a funnel or
    # A/B test must still reach arbitration.
    "conversion funnel", "a/b test",
    "motion graphics",
    "backlink",
    "backlinks",
    "link building",
    # 2026-10-22 run 13: "copywriting" moved OUT of the hard-reject set
    # into the NEGATIVE core group "copy_content" (see above). The hard
    # reject also killed two genuine app-build briefs whose title is the
    # platform label "Copywriting" (rowids 20615 / 20664). Copy-only work
    # still rejects: a copywriting title with no app vocabulary in the
    # body hits title_core_negative_no_body_positive.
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
    # Review/rating manipulation phrasing (رفع تقييم تطبيق أبل ستور).
    "رفع تقييم",
    # Developer-account purchase requests (شراء حساب مطوّر Google Play
    # Console) -- account trading, never app development.
    "شراء حساب",
    # PCB/hardware engineering gigs reach mobile via platform-name vocab.
    "pcb",
    # Gambling/real-money gaming products are out of scope (policy block).
    "gambling", "casino", "igaming", "jackpot", "poker", "roulette",
    "blackjack", "satta matka", "spin and win", "spin win", "lucky jet",
    "sportsbook", "sports betting", "slot machine",
    # Dating/online-matchmaking apps and platforms are out of scope
    # (policy block, 2026-09-13): same as gambling -- ALWAYS reject.
    # Undoes run-2 dating-app positive cores (rows 18963/19070/18937).
    # Corpus sweep (latest-1000): 'dating app'/'online dating' hit exactly
    # 18963 + 19070; Arabic 'موقع تعارف' hits 18937 ('dating' bare also
    # matches 19087 'history dating back to 2002' -- innocent, kept OUT).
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
    "wechat",
    # 'lead generation' REMOVED from HARD_REJECT (2026-09-13 run 2): run-1
    # edit3 removed it from backend but mobile_app/ai_ml still hard-rejected.
    # rowid 19032 'Factory Office Automation Bots' (ERP/backend automation
    # build) died Hard-Reject on this phrase -- genuine build scope with a
    # marketing sub-task. Backend/marketing negative cores already route
    # pure marketing and build+marketing hybrids to arbitration;
    # 'digital marketing' below was already de-listed on the same principle.
    # 'digital marketing' NOT hard-rejected (2026-08-28 audit): same
    # enumeration-misfire pattern as data entry/illustrator
    # (freelancer:40676186). Marketing negative core still rejects pure
    # marketing; build+marketing hybrids correctly route to arbitration.
    # Hardware/IoT/firmware manufacturing is out of scope: physical product
    # builds (wearables, sensors, embedded) that reach any category via
    # generic software vocab (gps, analytics, mobile).  Rowid 13128
    # 'AI-Powered Football Shorts Prototype' literally contains both phrases;
    # hard-rejecting avoids wasting Gemini API calls.
    "wearable electronics", "embedded firmware",
    # Arbitration-none sweep (2026-09 run-c audit): deterministic rejects for
    # the 53 single-arb none jobs. Validated via clear_keyword_profile_cache
    # replay over DB-accepted + window-accepted + 5 flip-risk rows: 0 flips,
    # no change to flip-risk 3810/3912/3969/4184/4387 (still arbitration).
    "android testers", "manual testing", "software testing",
    "test the mobile app", "electrical maintenance", "maintenance engineer",
    "apple store", "رفع تطبيقي", "متجر بلاي", "حالات اختبار",
    "mobile app test", "qa tester", "app testing", "root unroot",
    "earn commission", "commission bringing", "referral commission",
    "referral fee", "collect your share", "refer clients",
    "pass along opportunities", "partner with my development team",
    "sales partner",

    # Desktop cross-platform packaging is NOT a mobile deliverable (2026-10-05
    # run 3, rowid 11011 'Cross-Platform Data Science Tool'). Blocking ai_ml and
    # data_analysis was not enough: the posting re-routed here on its bare
    # 'cross-platform' supporting positive (weight 3) and was still delivered.
    # The discriminator is the packaging target, not the word 'cross-platform':
    # installable Win/macOS/Linux packages, or an Electron/Qt build, cannot ship
    # to the App Store or Play Store. Flutter / React Native / native Android
    # work is untouched.
    "installable packages or binaries", "electron, qt",
    # Self-promotion is 'not a job at all' (acceptance policy 3) in every
    # category, not just backend/frontend. Rowid 11160 advertises a
    # ready-made Expo + React Native e-commerce system for sale and re-routed
    # here on its own 'Mobile App (iOS & Android)' feature bullet.
    "i am offering a complete", "suitable for any brand",
}


# Noise: intentionally unscored terms that are too ambiguous to classify.
NOISE_KEYWORDS = {
    "system", "systems",
    "platform", "platforms",
    "api",
    "app", "apps", "application", "applications",
    "user", "users",
    "ui", "ux",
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
