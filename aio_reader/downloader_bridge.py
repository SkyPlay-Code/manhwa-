# aio_reader/downloader_bridge.py

import httpx
import sys
import os
import subprocess
import re
import json
import asyncio
from pathlib import Path

# Port where AIO-Webtoon-Downloader's built-in REST API is hosted
API_BASE_URL = os.getenv("AIO_API_URL", "http://localhost:8000")

async def fetch_series_info(url: str) -> dict:
    """Retrieves metadata from core scraping service."""
    async with httpx.AsyncClient(timeout=45.0) as client:
        response = await client.get(f"{API_BASE_URL}/api/info", params={"url": url})
        response.raise_for_status()
        return response.json()

async def fetch_chapters_list(url: str) -> list[dict]:
    """Retrieves chapter indexes from core scraping service."""
    async with httpx.AsyncClient(timeout=45.0) as client:
        response = await client.get(f"{API_BASE_URL}/api/chapters", params={"url": url})
        response.raise_for_status()
        return response.json()

async def fetch_chapter_image_urls(url: str, chapter_id: str) -> list[str]:
    """Fetches high-quality raw image links for a specific chapter ID."""
    async with httpx.AsyncClient(timeout=45.0) as client:
        response = await client.get(
            f"{API_BASE_URL}/api/chapter_images", 
            params={"url": url, "chapter_id": chapter_id}
        )
        response.raise_for_status()
        return response.json()

async def download_protected_image(img_url: str, local_save_path: Path):
    """
    Downloads protected images behind Cloudflare or hotlink challenge layers.
    It proxies requests to the core server and handles either direct streaming or redirects.
    """
    async with httpx.AsyncClient(timeout=30.0) as client:
        response = await client.get(f"{API_BASE_URL}/api/download_image", params={"url": img_url})
        response.raise_for_status()
        
        # Check if API returned JSON containing cache url or streamed binary data directly
        content_type = response.headers.get("content-type", "")
        if "application/json" in content_type:
            data = response.json()
            temp_path = data.get("url")
            if temp_path:
                temp_url = f"{API_BASE_URL}{temp_path}" if temp_path.startswith("/") else temp_path
                temp_resp = await client.get(temp_url)
                temp_resp.raise_for_status()
                local_save_path.write_bytes(temp_resp.content)
            else:
                raise Exception("Empty temp URL returned by scraper proxy.")
        else:
            # Direct binary image stream
            local_save_path.write_bytes(response.content)

async def search_manhwa_cli(query: str) -> list[dict]:
    """
    Executes standard fuzzy CLI search asynchronously and compiles matched records.
    Runs 'python aio-dl.py --search "query"'.
    """
    script_path = Path(__file__).resolve().parent.parent / "aio-dl.py"
    
    process = await asyncio.create_subprocess_exec(
        sys.executable, str(script_path), "--search", query,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE
    )
    
    stdout, stderr = await process.communicate()
    results = []
    
    if process.returncode == 0:
        try:
            out_str = stdout.decode("utf-8").strip()
            # If search engine returns structured json
            if out_str.startswith("[") or out_str.startswith("{"):
                return json.loads(out_str)
            
            # Line-by-line regex parsing fallback
            # Matches strings like: [asuracomic] Solo Leveling (https://asuracomic.net/series/solo-leveling)
            matches = re.findall(r'\[([^\]]+)\]\s+([^\(]+)\s+\((https?://[^\)]+)\)', out_str)
            for src, title, link in matches:
                results.append({
                    "title": title.strip(),
                    "source": src.strip(),
                    "url": link.strip()
                })
        except Exception as e:
            print(f"[BRIDGE] Error parsing CLI output: {e}")
            
    return results