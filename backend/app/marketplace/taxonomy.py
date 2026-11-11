"""Service categories. A category decides which court hears disputes about its listings (see courts.py).

The taxonomy is code, not data: listings store the slugs, and the API validates them against this module.
"""
from __future__ import annotations
from dataclasses import dataclass


@dataclass(frozen=True)
class Subcategory:
    slug: str
    name: str


@dataclass(frozen=True)
class Category:
    slug: str
    name: str
    tagline: str
    icon: str          # icon key understood by the frontend (frontend/src/components/Icon.tsx)
    court_key: str     # key in courts.COURTS
    subcategories: tuple[Subcategory, ...]

    def subcategory(self, slug: str) -> Subcategory | None:
        return next((s for s in self.subcategories if s.slug == slug), None)


def _cat(slug: str, name: str, tagline: str, icon: str, court_key: str, *subs: tuple[str, str]) -> Category:
    return Category(slug, name, tagline, icon, court_key, tuple(Subcategory(s, n) for s, n in subs))


CATEGORIES: tuple[Category, ...] = (
    _cat("graphics-design", "Graphics & Design", "Logos, brands and everything visual", "palette", "design",
         ("logo-design", "Logo Design"), ("brand-style-guides", "Brand Style Guides"),
         ("illustration", "Illustration"), ("web-app-design", "Website & App Design"),
         ("social-media-design", "Social Media Design"), ("packaging-labels", "Packaging & Labels"),
         ("presentation-design", "Presentation Design"), ("business-cards-stationery", "Business Cards & Stationery"),
         ("character-design", "Character Design"), ("3d-modeling", "3D Modeling"),
         ("book-album-covers", "Book & Album Covers"), ("infographics", "Infographic Design")),
    _cat("programming-tech", "Programming & Tech", "Websites, apps, automation and Web3", "code", "tech",
         ("website-development", "Website Development"), ("web-applications", "Web Applications"),
         ("mobile-apps", "Mobile App Development"), ("smart-contracts-web3", "Smart Contracts & Web3"),
         ("ai-development", "AI Development"), ("chatbots", "Chatbot Development"),
         ("game-development", "Game Development"), ("apis-integrations", "APIs & Integrations"),
         ("devops-cloud", "DevOps & Cloud"), ("qa-testing", "QA & Testing"),
         ("scripting-automation", "Scripting & Automation"), ("databases", "Databases")),
    _cat("digital-marketing", "Digital Marketing", "Get found, get followers, get customers", "megaphone", "writing",
         ("seo", "Search Engine Optimization"), ("social-media-marketing", "Social Media Marketing"),
         ("paid-advertising", "Paid Advertising"), ("email-marketing", "Email Marketing"),
         ("content-strategy", "Content Strategy"), ("influencer-marketing", "Influencer Marketing"),
         ("marketing-analytics", "Marketing Analytics"), ("community-management", "Community Management")),
    _cat("video-animation", "Video & Animation", "Edits, explainers and motion graphics", "film", "media",
         ("video-editing", "Video Editing"), ("animated-explainers", "Animated Explainers"),
         ("logo-animation", "Logo Animation"), ("visual-effects", "Visual Effects"),
         ("short-form-video", "Short-Form Video"), ("subtitles-captions", "Subtitles & Captions"),
         ("3d-product-animation", "3D Product Animation"), ("intros-outros", "Intros & Outros")),
    _cat("writing-translation", "Writing & Translation", "Words that work, in any language", "pen", "writing",
         ("articles-blog-posts", "Articles & Blog Posts"), ("copywriting", "Copywriting"),
         ("proofreading-editing", "Proofreading & Editing"), ("translation", "Translation"),
         ("technical-writing", "Technical Writing"), ("resume-writing", "Resume Writing"),
         ("scriptwriting", "Scriptwriting"), ("ux-writing", "UX Writing"), ("creative-writing", "Creative Writing")),
    _cat("music-audio", "Music & Audio", "Voices, mixes and original music", "music", "media",
         ("voice-over", "Voice Over"), ("mixing-mastering", "Mixing & Mastering"),
         ("music-production", "Music Production"), ("podcast-editing", "Podcast Editing"),
         ("songwriting", "Songwriting"), ("sound-design", "Sound Design"),
         ("jingles-intros", "Jingles & Intros"), ("audiobook-production", "Audiobook Production")),
    _cat("business", "Business", "Plans, research and day-to-day operations", "briefcase", "business",
         ("virtual-assistant", "Virtual Assistant"), ("business-plans", "Business Plans"),
         ("market-research", "Market Research"), ("project-management", "Project Management"),
         ("legal-consulting", "Legal Consulting"), ("hr-consulting", "HR Consulting"),
         ("customer-support", "Customer Support"), ("ecommerce-management", "E-Commerce Management")),
    _cat("finance", "Finance", "Books, models and funding", "chart", "business",
         ("bookkeeping", "Bookkeeping"), ("financial-modeling", "Financial Modeling"),
         ("tax-consulting", "Tax Consulting"), ("fundraising", "Fundraising"),
         ("tokenomics", "Tokenomics"), ("financial-planning", "Financial Planning")),
    _cat("ai-services", "AI Services", "Put models and agents to work", "sparkles", "tech",
         ("ai-agents", "AI Agents"), ("prompt-engineering", "Prompt Engineering"),
         ("model-fine-tuning", "Model Fine-Tuning"), ("ai-integrations", "AI Integrations"),
         ("ai-art", "AI Art"), ("data-labeling", "Data Labeling")),
    _cat("data", "Data", "Analysis, dashboards and pipelines", "database", "tech",
         ("data-analysis", "Data Analysis"), ("data-visualization", "Data Visualization"),
         ("data-engineering", "Data Engineering"), ("machine-learning", "Machine Learning"),
         ("data-scraping", "Data Scraping"), ("dashboards", "Dashboards")),
    _cat("photography", "Photography", "Shoots, retouching and product images", "camera", "design",
         ("product-photography", "Product Photography"), ("photo-retouching", "Photo Retouching"),
         ("portrait-photography", "Portrait Photography"), ("real-estate-photography", "Real Estate Photography"),
         ("food-photography", "Food Photography"), ("event-photography", "Event Photography")),
    _cat("consulting", "Consulting & Coaching", "Expert advice, one session at a time", "compass", "business",
         ("career-coaching", "Career Coaching"), ("startup-consulting", "Startup Consulting"),
         ("tech-consulting", "Tech Consulting"), ("marketing-consulting", "Marketing Consulting"),
         ("language-tutoring", "Language Tutoring"), ("life-coaching", "Life Coaching")),
)

_BY_SLUG = {c.slug: c for c in CATEGORIES}


def category(slug: str | None) -> Category | None:
    return _BY_SLUG.get(slug or "")


def category_name(slug: str | None) -> str | None:
    found = category(slug)
    return found.name if found else None


def subcategory_name(category_slug: str | None, subcategory_slug: str | None) -> str | None:
    found = category(category_slug)
    sub = found.subcategory(subcategory_slug or "") if found else None
    return sub.name if sub else None
