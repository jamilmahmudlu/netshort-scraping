"""Multi-site scraping framework.

Site-specific code lives in ``scraper.scrapers``; the shared machinery
(fetching, proxies, anti-bot, pipelines) lives in ``scraper.core`` and
``scraper.pipelines``. A new site is a new class in ``scraper.scrapers``.
"""

__version__ = "1.0.0"
