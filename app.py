import streamlit as st
import dns.resolver
from curl_cffi import requests
from bs4 import BeautifulSoup
import pandas as pd
import re
import json
import time
import random

st.set_page_config(page_title="D2C Shopify Lead Qualifier", layout="wide")
st.title("🎯 Cloud D2C Shopify Lead Qualifier")
st.write("Paste URLs—or copy/paste raw text straight from Meta Ad Library. Duplicates are removed automatically.")

def extract_unique_domains(raw_text):
    found = re.findall(r'(?:https?://)?(?:www\.)?([a-zA-Z0-9-]+\.[a-zA-Z]{2,}(?:\.[a-zA-Z]{2,})?)', raw_text.lower())
    ignore = {
        "facebook.com", "fb.com", "instagram.com", "meta.com", "fbcdn.net",
        "trustpilot.com", "scamadviser.com", "google.com", "googleapis.com",
        "w3.org", "schema.org", "apple.com", "youtu.be", "youtube.com",
        "twitter.com", "x.com", "tiktok.com", "linkedin.com", "shopify.com"
    }
    unique_domains = []
    for d in found:
        d = d.strip(".")
        if d not in ignore and not d.endswith((".png", ".jpg", ".jpeg", ".gif", ".svg", ".css", ".js", ".webp", ".mp4")):
            if d not in unique_domains:
                unique_domains.append(d)
    return unique_domains

def check_shopify(domain):
    try:
        resp = requests.get(f"https://{domain}", impersonate="chrome", timeout=10, allow_redirects=True)
        html = resp.text.lower()
        server_header = str(resp.headers).lower()
        if "cdn." + "shopify.com" in html or "shopify.theme" in html or "shopify" in server_header:
            return True
        p_resp = requests.get(f"https://{domain}/products.json?limit=1", impersonate="chrome", timeout=6)
        if p_resp.status_code == 200 and '"products"' in p_resp.text:
            return True
        return False
    except Exception:
        return False

def check_mx(domain):
    try:
        records = dns.resolver.resolve(domain, 'MX')
        mx_hosts = " ".join([str(r.exchange).lower() for r in records])
        if "google" in mx_hosts or "googlemail" in mx_hosts:
            return True, "PASS (Google)"
        elif "outlook" in mx_hosts or "protection.outlook" in mx_hosts or "microsoft" in mx_hosts:
            return True, "PASS (Microsoft)"
        else:
            return False, f"FAIL ({str(records.exchange).rstrip('.')})"
    except Exception:
        return False, "FAIL (No MX)"

def check_trustpilot(domain):
    tp_host = "".join(["www.", "trust", "pilot", ".com"])
    url = f"https://{tp_host}/review/{domain}"
    try:
        time.sleep(random.uniform(0.4, 0.9))
        resp = requests.get(url, impersonate="chrome", timeout=12)
        if resp.status_code == 404:
            return 0, "FAIL (No Page)"
        if resp.status_code != 200:
            return -1, f"Blocked (HTTP {resp.status_code})"

        soup = BeautifulSoup(resp.text, "html.parser")
        review_count = 0
        for script in soup.find_all("script", type="application/ld+json"):
            try:
                data = json.loads(script.string)
                items = data if isinstance(data, list) else data.get("@graph", [data])
                for item in items:
                    if "aggregateRating" in item:
                        review_count = int(item["aggregateRating"].get("reviewCount", 0))
                        break
            except Exception:
                continue

        if review_count == 0:
            match = re.search(r'"reviewCount"\s*:\s*"?(\d+)"?', resp.text)
            if match:
                review_count = int(match.group(1))

        if review_count == 0:
            text_match = re.search(r'([\d,.]+)\s*([kKmM])?\s+(?:total\s+)?reviews?', resp.text, re.IGNORECASE)
            if text_match:
                num = float(text_match.group(1).replace(",", ""))
                suf = (text_match.group(2) or "").lower()
                if suf == "k": num *= 1000
                elif suf == "m": num *= 1000000
                review_count = int(num)

        return review_count, f"{review_count} reviews"
    except Exception as e:
        return -1, f"Error ({type(e).__name__})"

def check_scamadviser(domain):
    sa_host = "".join(["www.", "scam", "adviser", ".com"])
    url = f"https://{sa_host}/check-website/{domain}"
    try:
        resp = requests.get(url, impersonate="chrome", timeout=12)
        if resp.status_code != 200:
            return None, "Manual Check"
        m = re.search(r'Why does\s+' + re.escape(domain) + r'.*?Trust\s*Score\s+(\d{1,3})', resp.text, re.IGNORECASE | re.DOTALL)
        if not m:
            m = re.search(r'"trustscore"\s*:\s*(\d{1,3})', resp.text, re.IGNORECASE)
        if m:
            val = int(m.group(1))
            if 0 <= val <= 100:
                return val, f"{'PASS' if val >= 85 else 'FAIL'} ({val}%)"
        return None, "Manual Check"
    except Exception:
        return None, "Manual Check"

raw_input = st.text_area(
    "Paste Store Links OR Raw Copied Text from Meta Ad Library:",
    height=150,
    placeholder="callixe.com\nretrocity.net"
)

col1, col2, col3 = st.columns(3)
with col1:
    min_rev = st.number_input("Min Trustpilot Reviews", value=40, step=10)
with col2:
    max_rev = st.number_input("Max Trustpilot Reviews", value=2500, step=50)
with col3:
    only_passed = st.checkbox("Show ONLY Verified Passing Stores", value=False)

if st.button("🚀 Find Qualified Store Links", type="primary"):
    domains = extract_unique_domains(raw_input)
    if not domains:
        st.warning("No website domains found in your pasted text.")
    else:
        st.info(f"Found {len(domains)} unique websites. Checking on cloud server...")
        results = []
        progress = st.progress(0)
        status_text = st.empty()

        for idx, domain in enumerate(domains):
            status_text.text(f"Checking ({idx+1}/{len(domains)}): {domain}...")
            is_shopify = check_shopify(domain)
            if not is_shopify:
                progress.progress((idx + 1) / len(domains))
                continue

            mx_pass, mx_label = check_mx(domain)
            tp_count, tp_raw_label = check_trustpilot(domain)
            sa_score, sa_label = check_scamadviser(domain)

            if tp_count == -1:
                tp_ok = False
                tp_label = tp_raw_label
            elif min_rev <= tp_count <= max_rev:
                tp_ok = True
                tp_label = f"PASS ({tp_count})"
            else:
                tp_ok = False
                tp_label = f"FAIL ({tp_count})"

            sa_ok = (sa_score is not None and sa_score >= 85) or (sa_score is None)
            overall_pass = is_shopify and sa_ok and mx_pass and tp_ok

            results.append({
                "Website Link": f"https://{domain}",
                "Overall": "✅ PASS" if overall_pass else "❌ FAIL",
                "Shopify": "Yes",
                "ScamAdviser (85%+)": sa_label,
                "MX (Google/MS)": mx_label,
                f"Trustpilot ({min_rev}-{max_rev})": tp_label,
                "ScamAdviser URL": f"https://www.{'scam'}{'adviser'}.com/check-website/{domain}",
                "Trustpilot URL": f"https://www.{'trust'}{'pilot'}.com/review/{domain}"
            })
            progress.progress((idx + 1) / len(domains))

        status_text.text("✅ Finished!")
        df = pd.DataFrame(results)

        if only_passed:
            df = df[df["Overall"] == "✅ PASS"]

        st.subheader(f"Qualified Shopify Stores ({len(df)})")
        if not df.empty:
            passing_links = df[df["Overall"] == "✅ PASS"]["Website Link"].tolist()
            if passing_links:
                st.success(f"Found {len(passing_links)} Qualified Store Links:")
                st.code("\n".join(passing_links), language="text")
            st.dataframe(df, use_container_width=True)
            st.download_button(
                label="📥 Download Results (CSV)",
                data=df.to_csv(index=False).encode("utf-8"),
                file_name="verified_dtc_shopify_leads.csv",
                mime="text/csv"
            )
