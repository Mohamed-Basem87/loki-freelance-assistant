"""Run the independent LinkedIn and Wuzzuf scraper processes in one cycle."""
import asyncio

try:
    from .linkedin_scraper import run as run_linkedin
    from .wuzzuf_scraper import run as run_wuzzuf
except ImportError:  # direct execution from scraper/scraper.py
    from linkedin_scraper import run as run_linkedin
    from wuzzuf_scraper import run as run_wuzzuf


async def main():
    results = await asyncio.gather(
        run_linkedin(), run_wuzzuf(), return_exceptions=True
    )
    failures = [result for result in results if isinstance(result, Exception)]
    if failures:
        for failure in failures:
            print(f"[Scraper] platform run failed: {type(failure).__name__}: {failure}")
        raise RuntimeError(f"{len(failures)} platform scraper(s) failed")
    return results


if __name__ == "__main__":
    asyncio.run(main())
