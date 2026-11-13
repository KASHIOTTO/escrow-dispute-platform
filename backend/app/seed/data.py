"""Demo content: invented people, listings and order history for a local chain. Nothing here is a real person.

Accounts map to Anvil's development wallets by index (the node is started with 40 of them). Index 0 deploys the
contracts and index 9 is the keeper, so neither is a persona.
"""
from __future__ import annotations
from dataclasses import dataclass


def wei(amount_eth: float) -> str:
    return str(int(round(amount_eth * 1000)) * 10**15)


@dataclass(frozen=True)
class Persona:
    index: int
    username: str
    name: str
    role: str            # client | seller | juror
    headline: str
    country: str
    bio: str = ""
    skills: tuple[str, ...] = ()
    languages: tuple[tuple[str, str], ...] = (("English", "Fluent"),)
    education: tuple[tuple[str, str, int], ...] = ()
    certifications: tuple[tuple[str, str, int], ...] = ()
    member_days: int = 200


@dataclass(frozen=True)
class Listing:
    key: str
    seller: str
    title: str
    category: str
    subcategory: str
    description: str
    tags: tuple[str, ...]
    packages: tuple[tuple[str, str, float, int, int, tuple[str, ...]], ...]  # name, description, eth, days, revisions, features
    requirements: str = "Tell me about your project, your audience and any references you like."
    faqs: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class PastOrder:
    """A finished order: requested, accepted, funded, delivered, approved and reviewed."""

    listing: str
    client: str
    tier: str
    days_ago: int
    rating: int
    review: str
    reply_rating: int = 5
    reply: str = "Clear brief and quick feedback. A pleasure to work with."
    requirements: str = "Details are in the attached brief. Happy to answer questions."


CLIENTS = (
    Persona(1, "maya_chen", "Maya Chen", "client", "Founder at a small fintech startup", "United States",
            "I run a four-person startup and hire specialists for design, engineering and launch content.",
            member_days=420),
    Persona(2, "daniel_okafor", "Daniel Okafor", "client", "Product manager and indie game hobbyist", "Canada",
            "By day I ship B2B software. By night I am slowly building a cozy farming game.", member_days=260),
)

SELLERS = (
    Persona(3, "lena_brandt", "Lena Brandt", "seller", "Brand identity and logo designer", "Germany",
            "Ten years of identity work for studios and startups. I design marks that still work at 16 pixels.",
            ("Logo design", "Brand identity", "Typography", "Adobe Illustrator", "Figma"),
            (("German", "Native"), ("English", "Fluent")),
            (("Bauhaus-Universität Weimar", "B.A. Visual Communication", 2014),), member_days=900),
    Persona(4, "kofi_mensah", "Kofi Mensah", "seller", "Full-stack developer: React, Node and PostgreSQL", "Ghana",
            "I build web applications end to end and care about tests, accessibility and handover documents.",
            ("React", "TypeScript", "Node.js", "PostgreSQL", "FastAPI", "Docker"),
            (("English", "Native"), ("French", "Conversational")),
            (("KNUST", "B.Sc. Computer Engineering", 2016),),
            (("AWS Certified Developer", "Amazon Web Services", 2022),), member_days=780),
    Persona(5, "sofia_marin", "Sofía Marín", "seller", "Video editor for creators and product teams", "Spain",
            "I cut YouTube essays, product launches and short-form clips. Fast turnarounds, tidy project files.",
            ("Premiere Pro", "DaVinci Resolve", "After Effects", "Color grading", "Sound design"),
            (("Spanish", "Native"), ("English", "Fluent")), member_days=610),
    Persona(6, "arjun_rao", "Arjun Rao", "seller", "Smart contract engineer and auditor", "India",
            "Solidity since 2018. I write, test and review contracts, with Foundry test suites you can keep.",
            ("Solidity", "Foundry", "Security review", "EVM", "Gas optimisation"),
            (("English", "Fluent"), ("Hindi", "Native")),
            (("IIT Madras", "B.Tech. Computer Science", 2017),), member_days=540),
    Persona(7, "chloe_dubois", "Chloé Dubois", "seller", "Voice-over artist, English and French", "France",
            "Warm, clear narration from a treated home studio. Commercials, explainers, e-learning and games.",
            ("Voice-over", "Narration", "Audio editing", "Character voices"),
            (("French", "Native"), ("English", "Fluent")), member_days=480),
    Persona(8, "tomas_novak", "Tomáš Novák", "seller", "Copywriter for SaaS and developer tools", "Czechia",
            "I turn feature lists into pages people actually read. Former technical writer.",
            ("Copywriting", "Landing pages", "Technical writing", "UX writing", "SEO"),
            (("Czech", "Native"), ("English", "Fluent")), member_days=700),
    Persona(10, "hana_sato", "Hana Sato", "seller", "Illustrator and character designer", "Japan",
            "Character sheets, key art and book covers in a soft painterly style.",
            ("Illustration", "Character design", "Procreate", "Clip Studio Paint"),
            (("Japanese", "Native"), ("English", "Conversational")), member_days=350),
    Persona(11, "omar_haddad", "Omar Haddad", "seller", "Data analyst: dashboards, SQL and Python", "Jordan",
            "I clean messy data and build dashboards that answer one question well.",
            ("SQL", "Python", "pandas", "Looker Studio", "Power BI", "dbt"),
            (("Arabic", "Native"), ("English", "Fluent")),
            certifications=(("Google Data Analytics", "Google", 2021),), member_days=430),
    Persona(12, "priya_nair", "Priya Nair", "seller", "SEO and content strategist", "United Kingdom",
            "Technical SEO audits and content plans for small product companies.",
            ("SEO", "Content strategy", "Keyword research", "Analytics"), member_days=390),
    Persona(13, "marcus_bell", "Marcus Bell", "seller", "Startup advisor and financial modeller", "United States",
            "Ex-operator. I build fundraising models and help founders prepare for diligence.",
            ("Financial modelling", "Fundraising", "Pitch decks", "Unit economics"),
            education=(("University of Michigan", "MBA", 2012),), member_days=820),
    Persona(14, "ines_costa", "Inês Costa", "seller", "Product and food photographer", "Portugal",
            "Studio product photography and careful retouching for small online shops.",
            ("Product photography", "Retouching", "Lightroom", "Capture One"),
            (("Portuguese", "Native"), ("English", "Fluent")), member_days=300),
    Persona(15, "yuki_tanaka", "Yuki Tanaka", "seller", "AI engineer: agents, retrieval and evaluation", "Japan",
            "I build small, well-evaluated LLM features: retrieval, tool use and guardrails.",
            ("Python", "LLM applications", "Retrieval", "Evaluation", "Prompt design"),
            (("Japanese", "Native"), ("English", "Fluent")), member_days=240),
)

_JUROR_NAMES = (
    ("amara_osei", "Amara Osei", "Ghana", "Arbitration paralegal"), ("ben_carter", "Ben Carter", "Australia", "Retired QA lead"),
    ("carla_ruiz", "Carla Ruiz", "Mexico", "Freelance art director"), ("dmitri_volkov", "Dmitri Volkov", "Estonia", "Backend engineer"),
    ("elif_kaya", "Elif Kaya", "Türkiye", "Contracts lawyer"), ("farid_rahimi", "Farid Rahimi", "Netherlands", "Product designer"),
    ("grace_kim", "Grace Kim", "South Korea", "Technical editor"), ("hugo_lambert", "Hugo Lambert", "Belgium", "Audio engineer"),
    ("isla_mcleod", "Isla McLeod", "United Kingdom", "Project manager"), ("jonas_berg", "Jonas Berg", "Sweden", "Security researcher"),
    ("kavya_iyer", "Kavya Iyer", "India", "Data scientist"), ("luca_moretti", "Luca Moretti", "Italy", "Motion designer"),
    ("mei_lin", "Mei Lin", "Singapore", "Accountant"), ("noah_fischer", "Noah Fischer", "Austria", "Translator"),
    ("olivia_grant", "Olivia Grant", "Ireland", "Marketing consultant"),
)
JURORS = tuple(
    Persona(16 + i, username, name, "juror", f"{job} · Pact juror", country,
            f"{job}. I stake JURY and review disputed deliveries in my free time.", member_days=150 + 17 * i)
    for i, (username, name, country, job) in enumerate(_JUROR_NAMES)
)
PERSONAS = CLIENTS + SELLERS + JURORS

_STD_FAQ = (("Do you offer revisions?", "Yes. Each package lists how many are included, and more can be added as a milestone."),
            ("How does payment work?", "Each milestone is held in escrow and released when you approve the delivery."))


def _packages(*tiers):
    return tuple(tiers)


LISTINGS = (
    Listing("logo", "lena_brandt", "I will design a minimalist logo and brand mark", "graphics-design", "logo-design",
            "A distinctive, simple mark built to work everywhere: app icon, favicon, signage and print.\n\n"
            "You get a short discovery call (or written brief), three directions, and refinement of the one you pick. "
            "Final files are vector, with clear-space and minimum-size rules.",
            ("logo", "brand mark", "minimalist", "vector"),
            _packages(("Basic", "One concept, two revisions, PNG and SVG", 0.04, 3, 2, ("1 concept", "PNG + SVG")),
                      ("Standard", "Three concepts, source files and a one-page usage sheet", 0.09, 5, 4,
                       ("3 concepts", "Source files", "Usage sheet")),
                      ("Premium", "Three concepts, full lock-up set, colour and type system", 0.18, 8, 6,
                       ("3 concepts", "Lock-up set", "Colour + type system", "Social kit"))), faqs=_STD_FAQ),
    Listing("brandguide", "lena_brandt", "I will create a complete brand style guide", "graphics-design", "brand-style-guides",
            "A practical guideline document your team will use: logo usage, colour, typography, imagery and layout "
            "examples, delivered as PDF plus the editable Figma file.",
            ("brand guide", "style guide", "figma"),
            _packages(("Basic", "10-page essentials guide", 0.12, 6, 2, ("Logo usage", "Colour", "Typography")),
                      ("Standard", "25-page guide with layout examples", 0.25, 10, 3,
                       ("Everything in Basic", "Layout examples", "Figma file")))),
    Listing("webapp", "kofi_mensah", "I will build a responsive React web application", "programming-tech", "web-applications",
            "From a clear spec to a deployed app: React + TypeScript frontend, a typed API, PostgreSQL, tests and CI.\n\n"
            "Work is split into milestones (design review, core features, polish and handover), so you only fund the "
            "next step.",
            ("react", "typescript", "web app", "postgres"),
            _packages(("Basic", "Single-page app, up to 3 screens, no backend", 0.25, 7, 2, ("3 screens", "Responsive", "Deployed preview")),
                      ("Standard", "Up to 8 screens with API and database", 0.8, 21, 3,
                       ("8 screens", "REST API", "PostgreSQL", "Auth")),
                      ("Premium", "Full product: 15 screens, tests, CI and handover docs", 1.8, 40, 4,
                       ("15 screens", "Tests + CI", "Handover docs", "30 days of fixes"))),
            "Share your spec or wireframes, the stack you prefer and where it should be deployed.", _STD_FAQ),
    Listing("api", "kofi_mensah", "I will design and build a REST API with documentation", "programming-tech", "apis-integrations",
            "A clean, documented API (FastAPI or Express) with OpenAPI docs, tests and a Docker setup.",
            ("api", "fastapi", "node", "openapi"),
            _packages(("Basic", "Up to 6 endpoints", 0.15, 5, 2, ("6 endpoints", "OpenAPI docs")),
                      ("Standard", "Up to 20 endpoints with auth and tests", 0.45, 12, 3,
                       ("20 endpoints", "Auth", "Test suite", "Docker")))),
    Listing("videoedit", "sofia_marin", "I will edit your YouTube video with clean pacing and sound", "video-animation", "video-editing",
            "Tight cuts, music, captions and colour for talking-head and essay-style videos up to 20 minutes.",
            ("youtube", "editing", "captions", "color grading"),
            _packages(("Basic", "Up to 5 minutes of finished video", 0.03, 2, 1, ("5 min", "Music + captions")),
                      ("Standard", "Up to 12 minutes with motion titles", 0.07, 4, 2, ("12 min", "Motion titles", "Colour grade")),
                      ("Premium", "Up to 20 minutes plus three vertical shorts", 0.14, 6, 3,
                       ("20 min", "3 shorts", "Thumbnail frame grabs"))),
            "Send a link to the raw footage, a reference video you like, and your channel.", _STD_FAQ),
    Listing("shorts", "sofia_marin", "I will turn long videos into short-form clips", "video-animation", "short-form-video",
            "Five to twenty vertical clips with captions and hooks, cut from your long-form video or podcast.",
            ("shorts", "reels", "tiktok", "captions"),
            _packages(("Basic", "5 clips", 0.025, 2, 1, ("5 clips", "Captions")),
                      ("Standard", "12 clips", 0.05, 4, 2, ("12 clips", "Captions", "Hook variants")))),
    Listing("contract", "arjun_rao", "I will write and test your Solidity smart contract", "programming-tech", "smart-contracts-web3",
            "Production-minded Solidity with a Foundry test suite (unit, fuzz and invariant tests), gas notes and a "
            "deployment script. Typical work: escrows, vesting, token sales, NFT mints, simple governance.",
            ("solidity", "foundry", "smart contract", "evm"),
            _packages(("Basic", "One contract up to 150 lines with unit tests", 0.3, 5, 2, ("1 contract", "Unit tests")),
                      ("Standard", "Up to three contracts with fuzz tests and deploy script", 0.9, 12, 3,
                       ("3 contracts", "Fuzz tests", "Deploy script")),
                      ("Premium", "A small protocol with invariant tests and a written threat model", 2.2, 25, 3,
                       ("Protocol", "Invariant tests", "Threat model", "Testnet deployment"))),
            "Describe what the contract must do, who the actors are and which chain you target.", _STD_FAQ),
    Listing("audit", "arjun_rao", "I will review your smart contract for security issues", "programming-tech", "smart-contracts-web3",
            "A line-by-line manual review with a written report: findings by severity, proof-of-concept tests and "
            "suggested fixes. Not a substitute for a full audit of a large protocol.",
            ("audit", "security", "solidity", "review"),
            _packages(("Basic", "Up to 300 lines", 0.4, 4, 1, ("300 lines", "Written report")),
                      ("Standard", "Up to 1,000 lines with PoC tests and a fix review", 1.1, 9, 2,
                       ("1,000 lines", "PoC tests", "Fix review")))),
    Listing("voice", "chloe_dubois", "I will record a professional voice-over in English or French", "music-audio", "voice-over",
            "Broadcast-quality narration, edited and levelled, delivered as WAV and MP3. Commercial rights included.",
            ("voice over", "narration", "french", "english"),
            _packages(("Basic", "Up to 150 words", 0.02, 2, 1, ("150 words", "WAV + MP3")),
                      ("Standard", "Up to 600 words, timed to your video", 0.06, 3, 2, ("600 words", "Timed to picture")),
                      ("Premium", "Up to 2,000 words with two tone options", 0.15, 5, 3,
                       ("2,000 words", "Two reads", "Split files"))),
            "Send the script, the tone you want and any pronunciation notes.", _STD_FAQ),
    Listing("copy", "tomas_novak", "I will write landing page copy for your SaaS product", "writing-translation", "copywriting",
            "Headline to footer: a landing page that explains what you do, who it is for and why now. Includes a "
            "messaging brief you can reuse for ads and email.",
            ("copywriting", "landing page", "saas", "messaging"),
            _packages(("Basic", "Hero section and three feature blocks", 0.05, 3, 2, ("Hero", "3 feature blocks")),
                      ("Standard", "Full landing page with messaging brief", 0.12, 6, 3, ("Full page", "Messaging brief")),
                      ("Premium", "Landing page, pricing page and three launch emails", 0.24, 10, 3,
                       ("2 pages", "3 emails", "Messaging brief"))), faqs=_STD_FAQ),
    Listing("docs", "tomas_novak", "I will write clear technical documentation for your API", "writing-translation", "technical-writing",
            "Quick-start, guides and reference docs written from your OpenAPI file and a short interview.",
            ("documentation", "api docs", "technical writing"),
            _packages(("Basic", "Quick-start guide", 0.06, 4, 2, ("Quick-start",)),
                      ("Standard", "Quick-start plus five guides", 0.18, 9, 3, ("Quick-start", "5 guides")))),
    Listing("character", "hana_sato", "I will illustrate an original character sheet", "graphics-design", "character-design",
            "Front, three-quarter and back views, an expression sheet and a colour palette for your original character.",
            ("character design", "illustration", "concept art"),
            _packages(("Basic", "One full-body pose, flat colour", 0.05, 4, 2, ("1 pose", "Flat colour")),
                      ("Standard", "Three views with shading", 0.11, 8, 3, ("3 views", "Shading", "Palette")),
                      ("Premium", "Three views, six expressions and a prop sheet", 0.2, 12, 4,
                       ("3 views", "6 expressions", "Prop sheet"))),
            "Describe the character and share any references. Fan art of existing characters is not offered.", _STD_FAQ),
    Listing("cover", "hana_sato", "I will paint a book cover illustration", "graphics-design", "book-album-covers",
            "A painted front cover with title lettering space planned in, delivered print-ready.",
            ("book cover", "illustration", "painting"),
            _packages(("Basic", "Front cover, e-book size", 0.09, 7, 2, ("Front cover",)),
                      ("Standard", "Front, spine and back, print-ready", 0.17, 12, 3, ("Full wrap", "Print-ready PDF")))),
    Listing("dashboard", "omar_haddad", "I will build an analytics dashboard from your data", "data", "dashboards",
            "From raw exports to a dashboard that answers your key questions, with a documented data model.",
            ("dashboard", "sql", "analytics", "looker studio"),
            _packages(("Basic", "One data source, one page", 0.06, 3, 2, ("1 source", "1 page")),
                      ("Standard", "Three sources, four pages, scheduled refresh", 0.16, 7, 3,
                       ("3 sources", "4 pages", "Refresh")),
                      ("Premium", "Warehouse model in dbt plus dashboards", 0.4, 14, 3, ("dbt model", "Dashboards", "Docs"))),
            faqs=_STD_FAQ),
    Listing("analysis", "omar_haddad", "I will analyse your dataset and write up the findings", "data", "data-analysis",
            "Cleaning, exploration and a short written report with charts and the notebook used to make them.",
            ("data analysis", "python", "pandas", "report"),
            _packages(("Basic", "One question, one dataset", 0.04, 3, 1, ("Report", "Notebook")),
                      ("Standard", "Up to five questions", 0.1, 6, 2, ("Report", "Notebook", "Slides")))),
    Listing("seo", "priya_nair", "I will run a technical SEO audit of your website", "digital-marketing", "seo",
            "Crawl, Core Web Vitals, indexation and internal linking review, with a prioritised fix list.",
            ("seo", "audit", "technical seo"),
            _packages(("Basic", "Up to 50 pages", 0.05, 3, 1, ("50 pages", "Fix list")),
                      ("Standard", "Up to 500 pages with keyword map", 0.13, 7, 2, ("500 pages", "Keyword map", "Call")))),
    Listing("contentplan", "priya_nair", "I will create a three-month content strategy", "digital-marketing", "content-strategy",
            "Audience research, topic clusters and a publishing calendar your team can run.",
            ("content strategy", "editorial calendar"),
            _packages(("Basic", "Topic clusters and 12 briefs", 0.08, 6, 2, ("12 briefs",)),
                      ("Standard", "Clusters, 30 briefs and calendar", 0.19, 12, 2, ("30 briefs", "Calendar")))),
    Listing("model", "marcus_bell", "I will build a fundraising financial model for your startup", "finance", "financial-modeling",
            "A three-statement model with scenario toggles, cohort-based revenue and a clean investor summary tab.",
            ("financial model", "fundraising", "startup"),
            _packages(("Basic", "Revenue and cost model, 24 months", 0.15, 5, 2, ("24-month model",)),
                      ("Standard", "Three-statement model with scenarios", 0.4, 10, 3, ("3 statements", "Scenarios")),
                      ("Premium", "Model, data-room checklist and two review calls", 0.75, 14, 3,
                       ("Model", "Data-room checklist", "2 calls"))), faqs=_STD_FAQ),
    Listing("pitch", "marcus_bell", "I will review your pitch deck and coach your pitch", "consulting", "startup-consulting",
            "Written slide-by-slide feedback and a recorded practice session with notes.",
            ("pitch deck", "fundraising", "coaching"),
            _packages(("Basic", "Written deck review", 0.06, 2, 1, ("Written review",)),
                      ("Standard", "Review plus a 60-minute practice session", 0.14, 4, 1, ("Review", "Practice session")))),
    Listing("product", "ines_costa", "I will photograph your products on clean backgrounds", "photography", "product-photography",
            "Ship me the product and get back retouched studio shots on white or coloured backgrounds.",
            ("product photography", "e-commerce", "retouching"),
            _packages(("Basic", "5 photos of one product", 0.05, 5, 1, ("5 photos",)),
                      ("Standard", "20 photos, up to four products", 0.15, 8, 2, ("20 photos", "4 products")),
                      ("Premium", "40 photos with lifestyle set-ups", 0.3, 12, 2, ("40 photos", "Lifestyle sets")))),
    Listing("retouch", "ines_costa", "I will retouch your product photos", "photography", "photo-retouching",
            "Background clean-up, colour correction and consistent shadows for catalogue images.",
            ("retouching", "photo editing"),
            _packages(("Basic", "10 images", 0.02, 2, 1, ("10 images",)),
                      ("Standard", "50 images", 0.08, 4, 2, ("50 images", "Colour matched")))),
    Listing("agent", "yuki_tanaka", "I will build an AI support agent grounded in your docs", "ai-services", "ai-agents",
            "A retrieval-backed assistant that answers from your documentation, with an evaluation set and a report "
            "on where it fails.",
            ("ai agent", "rag", "llm", "evaluation"),
            _packages(("Basic", "Prototype over one doc source", 0.2, 5, 2, ("Prototype", "1 source")),
                      ("Standard", "Production-ready service with evaluation set", 0.6, 12, 3,
                       ("Service", "Evaluation set", "Report")),
                      ("Premium", "Service, tool use and a feedback dashboard", 1.3, 20, 3,
                       ("Service", "Tools", "Dashboard"))), faqs=_STD_FAQ),
    Listing("prompts", "yuki_tanaka", "I will design and evaluate prompts for your LLM feature", "ai-services", "prompt-engineering",
            "A prompt (or prompt chain) with test cases and a short evaluation report.",
            ("prompt engineering", "evaluation", "llm"),
            _packages(("Basic", "One prompt with 20 test cases", 0.05, 3, 2, ("1 prompt", "20 tests")),
                      ("Standard", "Up to four prompts with 100 test cases", 0.15, 7, 3, ("4 prompts", "100 tests")))),
)

PAST_ORDERS = (
    PastOrder("logo", "maya_chen", "standard", 64, 5, "Three strong directions and the final mark looks great small. Files were tidy."),
    PastOrder("logo", "daniel_okafor", "basic", 31, 5, "Quick, thoughtful and exactly the simple mark I asked for."),
    PastOrder("brandguide", "maya_chen", "basic", 40, 4, "Useful guide. One round of changes on the colour pages, handled well."),
    PastOrder("webapp", "maya_chen", "basic", 52, 5, "Delivered early with a deployed preview and a clear README."),
    PastOrder("api", "daniel_okafor", "basic", 22, 5, "Clean endpoints, the docs page saved us a lot of time."),
    PastOrder("videoedit", "daniel_okafor", "standard", 18, 5, "Great pacing and the captions were spot on."),
    PastOrder("shorts", "maya_chen", "basic", 12, 4, "Good clips. Two of the hooks needed another pass."),
    PastOrder("contract", "maya_chen", "basic", 45, 5, "Well tested and the gas notes were a nice touch."),
    PastOrder("audit", "daniel_okafor", "basic", 27, 5, "Found a real issue in our withdraw flow and included a test for it."),
    PastOrder("voice", "maya_chen", "standard", 9, 5, "Lovely read, timed perfectly to our explainer."),
    PastOrder("voice", "daniel_okafor", "basic", 36, 5, "Fast delivery and a very natural tone."),
    PastOrder("copy", "maya_chen", "standard", 58, 5, "The page finally says what we do. The messaging brief is gold."),
    PastOrder("docs", "daniel_okafor", "basic", 14, 4, "Clear quick-start. Would have liked one more example."),
    PastOrder("character", "daniel_okafor", "standard", 20, 5, "My farmer character has never looked better. Wonderful expressions."),
    PastOrder("dashboard", "maya_chen", "basic", 25, 5, "One page that answers the question we care about. Exactly right."),
    PastOrder("seo", "maya_chen", "basic", 33, 4, "Thorough audit with a sensible priority order."),
    PastOrder("model", "maya_chen", "basic", 70, 5, "Investors asked for the model twice. It held up."),
    PastOrder("product", "daniel_okafor", "basic", 16, 5, "Crisp photos and consistent lighting across the set."),
    PastOrder("agent", "maya_chen", "basic", 7, 5, "The evaluation report was more valuable than I expected."),
    PastOrder("prompts", "daniel_okafor", "basic", 5, 5, "Solid test cases and honest notes on the failure modes."),
)
