"""
scripts/schedule_crawler.py — Coordinated multi-sport schedule crawler.

Orchestrates all six sport scrapers (MLB, NRL, AFL, FIFA, NASCAR, IndyCar)
with:
- Breadth-first event discovery (Chapter 6).
- Visited-URL deduplication.
- Parallel crawling via ThreadPoolExecutor (Chapter 19).
- Centralised error handling and logging.

Use standalone:
    python scripts/schedule_crawler.py --start 2026-06-01 --end 2026-06-15
"""

from __future__ import annotations

import logging, sys, time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

# Ensure project root is on path
_PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_PROJECT_ROOT))

from sports.mlb.scraper import MLBScheduleScraper
from sports.nrl.scraper import NRLScheduleScraper
from sports.afl.scraper import AFLScheduleScraper
from sports.fifa_worldcup.scraper import FIFAWorldCupScraper
from sports.nascar.scraper import NASCARScheduleScraper
from sports.indycar.scraper import IndyCarScheduleScraper

logger = logging.getLogger(__name__)


class ScheduleCrawler:
    """Coordinate multi-sport schedule crawling.

    Parameters
    ----------
    respect_robots: passed through to each scraper (default True).
    max_workers: ThreadPoolExecutor worker count (default 3).
    rate_limit_s: delay between requests per scraper (default 2.0s).
    """

    def __init__(
        self,
        respect_robots: bool = True,
        max_workers: int = 3,
        rate_limit_s: float = 2.0,
    ):
        self.max_workers = max_workers
        self.scrapers: Dict[str, Any] = {
            "mlb": MLBScheduleScraper(rate_limit_s=rate_limit_s),
            "nrl": NRLScheduleScraper(rate_limit_s=rate_limit_s),
            "afl": AFLScheduleScraper(rate_limit_s=rate_limit_s),
            "fifa": FIFAWorldCupScraper(rate_limit_s=rate_limit_s),
            "nascar": NASCARScheduleScraper(rate_limit_s=rate_limit_s),
            "indycar": IndyCarScheduleScraper(rate_limit_s=rate_limit_s),
        }
        # visited-URL tracking (Chapter 6 — avoid duplicates)
        self._visited_urls: set = set()
        # pass robots flag
        if not respect_robots:
            for s in self.scrapers.values():
                s.respect_robots = False

    # ------------------------------------------------------------------
    # public API
    # ------------------------------------------------------------------

    def crawl_all_schedules(
        self, start_date: str, end_date: str
    ) -> Dict[str, List[Dict[str, Any]]]:
        """Fetch schedules for all sports sequentially."""
        all_events: Dict[str, List[Dict[str, Any]]] = {}
        for sport_name, scraper in self.scrapers.items():
            logger.info("Crawling %s schedule…", sport_name.upper())
            try:
                events = scraper.fetch_schedule(start_date, end_date)
                self._mark_visited(scraper.base_url)
                all_events[sport_name] = events
                logger.info("  → %d events", len(events))
            except Exception as e:
                logger.error("Failed to crawl %s: %s", sport_name, e)
                all_events[sport_name] = []
        return all_events

    def crawl_with_threading(
        self, start_date: str, end_date: str
    ) -> Dict[str, List[Dict[str, Any]]]:
        """Parallel crawling using ThreadPoolExecutor (Chapter 19)."""
        results: Dict[str, List[Dict[str, Any]]] = {}
        with ThreadPoolExecutor(max_workers=self.max_workers) as executor:
            futures = {
                executor.submit(scraper.fetch_schedule, start_date, end_date): name
                for name, scraper in self.scrapers.items()
            }
            for future in as_completed(futures):
                name = futures[future]
                try:
                    results[name] = future.result()
                    self._mark_visited(self.scrapers[name].base_url)
                    logger.info("Thread %s: %d events", name.upper(), len(results[name]))
                except Exception as e:
                    logger.error("Thread for %s failed: %s", name, e)
                    results[name] = []
        return results

    def crawl_single(
        self, sport_name: str, start_date: str, end_date: str
    ) -> List[Dict[str, Any]]:
        """Crawl one sport."""
        scraper = self.scrapers.get(sport_name.lower())
        if not scraper:
            logger.error("Unknown sport: %s", sport_name)
            return []
        try:
            events = scraper.fetch_schedule(start_date, end_date)
            self._mark_visited(scraper.base_url)
            return events
        except Exception as e:
            logger.error("Crawl %s failed: %s", sport_name, e)
            return []

    # ------------------------------------------------------------------
    # event detail enrichment (breadth-first)
    # ------------------------------------------------------------------

    def enrich_event_details(
        self, sport_name: str, event_ids: List[str]
    ) -> Dict[str, Dict[str, Any]]:
        """Fetch full details for a list of event IDs (breadth-first)."""
        scraper = self.scrapers.get(sport_name.lower())
        if not scraper:
            return {}
        details: Dict[str, Dict[str, Any]] = {}
        for eid in event_ids:
            if eid in self._visited_urls:
                continue
            try:
                det = scraper.fetch_event_details(eid)
                if det:
                    details[eid] = det
                    self._mark_visited(eid)
            except Exception as e:
                logger.error("Detail fetch %s/%s failed: %s", sport_name, eid, e)
        return details

    # ------------------------------------------------------------------
    # helpers
    # ------------------------------------------------------------------

    def _mark_visited(self, url: str):
        self._visited_urls.add(url)

    @property
    def visited_count(self) -> int:
        return len(self._visited_urls)


# ===================================================================
# CLI entry point
# ===================================================================

def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
    import argparse

    parser = argparse.ArgumentParser(description="Multi-sport schedule crawler")
    parser.add_argument("--start", default=(datetime.now().strftime("%Y-%m-%d")), help="start date")
    parser.add_argument("--end", default=(datetime.now().strftime("%Y-%m-%d")), help="end date")
    parser.add_argument("--sport", default=None, help="single sport to crawl")
    parser.add_argument("--parallel", action="store_true", help="use parallel threads")
    parser.add_argument("--no-robots", action="store_true", help="ignore robots.txt")
    args = parser.parse_args()

    crawler = ScheduleCrawler(respect_robots=not args.no_robots)

    if args.sport:
        events = crawler.crawl_single(args.sport, args.start, args.end)
        print(f"{args.sport}: {len(events)} events")
        for ev in events[:5]:
            if isinstance(ev, dict):
                print(f"  {ev.get('name','?')} — {ev.get('venue','?')} — {ev.get('start_time','?')}")
            else:
                print(f"  {ev}")
    elif args.parallel:
        results = crawler.crawl_with_threading(args.start, args.end)
        for sport, evs in results.items():
            print(f"{sport}: {len(evs)} events")
    else:
        results = crawler.crawl_all_schedules(args.start, args.end)
        for sport, evs in results.items():
            print(f"{sport}: {len(evs)} events")


if __name__ == "__main__":
    main()
