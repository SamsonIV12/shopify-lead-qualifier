import streamlit as st
import dns.resolver
from curl_cffi import requests
import pandas as pd
import re
import json

st.set_page_config(page_title="D2C Shopify Lead Qualifier", layout="wide")
st.title("🎯 Cloud D2C Shopify Lead Qualifier")
st.write("Paste URLs—or copy/paste raw text straight from Meta Ad Library. Powered by Google Search API.")

serper_key = st.text_input("🔑 Paste Your Free Serper.dev API Key (from serper.dev):", type="password").strip()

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

@st.cache_data(ttl=86400)
def check_shopify(domain):
    try:
        resp = requests.get(f"https://{domain}", impersonate="chrome", timeout=30, allow_redirects=True)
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

@st.cache_data(ttl=86400)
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

def google_search_serper(query, api_key):
    host = "".join(["google.", "serper", ".dev"])
    url = f"https://{host}/search"
    resp = requests.post(
        url,
        headers={"X-API-KEY": api_key, "Content-Type": "application/json"},
        data=json.dumps({"q": query, "num": 5}),
        timeout=10
    )
    if resp.status_code != 200:
        return f"HTTP_ERR_{resp.status_code}: {resp.text[:80]}"

    data = resp.json()
    snippets = []
    kg = data.get("knowledgeGraph", {})
    if kg:
        snippets.append(str(kg))
    for item in data.get("organic", []):
        snippets.append(f"{item.get('title', '')} {item.get('snippet', '')} {item.get('link', '')} {item.get('ratingCount', '')}")
    return " ".join(snippets)


@st.cache_data(ttl=86400, show_spinner=False)
def _cached_tp_search(domain, api_key):
    tp_domain = "".join(["trust", "pilot", ".com"])
    host = "".join(["google.", "serper", ".dev"])
    resp = requests.post(
        f"https://{host}/search",
        headers={"X-API-KEY": api_key, "Content-Type": "application/json"},
        data=json.dumps({"q": f"{domain} {tp_domain} reviews", "num": 5}),
        timeout=15
    )
    return resp.status_code, resp.json() if resp.status_code == 200 else {}

def check_trustpilot_serper(domain, api_key):
    tp_domain = "".join(["trust", "pilot", ".com"])
    try:
        status, data = _cached_tp_search(domain, api_key)
        if status != 200:
            _cached_tp_search.clear()
            return -1, f"HTTP_ERR_{status}"
        brand = domain.split(".")[0]

        for item in data.get("organic", []):
            link = item.get("link", "").lower()
            if tp_domain in link and "/review/" in link and brand in link:
                if item.get("ratingCount"):
                    count = int(item["ratingCount"])
                    return count, f"{count} reviews"
                blob = f"{item.get('title', '')} {item.get('snippet', '')}"
                m = re.search(r'([\d,.]+)\s*([kKmM])?\s+(?:total\s+)?reviews?', blob, re.IGNORECASE)
                if m:
                    num = float(m.group(1).replace(",", ""))
                    suf = (m.group(2) or "").lower()
                    if suf == "k": num *= 1000
                    elif suf == "m": num *= 1000000
                    count = int(num)
                    return count, f"{count} reviews"
        return 0, "FAIL (0 / No Page)"
    except Exception as e:
        return -1, f"API Error ({type(e).__name__})"



@st.cache_data(ttl=86400, show_spinner=False)
def check_scamadviser_serper(domain, api_key):
    sa_domain = "".join(["scam", "adviser", ".com"])
    host = "".join(["google.", "serper", ".dev"])
    try:
        resp = requests.post(
            f"https://{host}/search",
            headers={"X-API-KEY": api_key, "Content-Type": "application/json"},
            data=json.dumps({"q": f"{domain} {sa_domain} trustscore", "num": 3}),
            timeout=10
        )
        if resp.status_code != 200:
            return None, "Manual Check"
        text = " ".join([f"{i.get('title','')} {i.get('snippet','')}" for i in resp.json().get("organic", [])])
        m = re.search(r'(?:trustscore|trust\s*score)[^\d]{0,30}(\d{1,3})\s*(?:/\s*100|%)', text, re.IGNORECASE)
        if not m:
            m = re.search(r'(\d{1,3})\s*/\s*100', text)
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
    if not serper_key:
        st.error("Please paste your free Serper.dev API key at the top first.")
    elif not domains:
        st.warning("No website domains found in your pasted text.")
    else:
        st.info(f"Found {len(domains)} unique websites. Checking via Google Search API...")
        results = []
        progress = st.progress(0)
        status_text = st.empty()

                for idx, domain in enumerate(domains):
            status_text.text(f"Checking ({idx+1}/{len(domains)}): {domain}...")
            is_shopify = check_shopify(domain)
            if not is_shopify:
                progress.progress((idx + 1) / len(domains))
                continue

            # Free check first (0 Serper credits!)
            mx_pass, mx_label = check_mx(domain)
            if not mx_pass:
                results.append({
                    "Website Link": f"https://{domain}",
                    "Overall": "❌ FAIL",
                    "Shopify": "Yes",
                    "ScamAdviser (85%+)": "Skipped (Saved Credit)",
                    "MX (Google/MS)": mx_label,
                    f"Trustpilot ({min_rev}-{max_rev})": "Skipped (Saved Credit)",
                    "ScamAdviser URL": f"https://www.{'scam'}{'adviser'}.com/check-website/{domain}",
                    "Trustpilot URL": f"https://www.{'trust'}{'pilot'}.com/review/{domain}"
                })
                progress.progress((idx + 1) / len(domains))
                continue

            # 1 credit: Check Trustpilot only if MX passed
            tp_count, tp_raw_label = check_trustpilot_serper(domain, serper_key)
            if tp_count == -1:
                tp_ok = False
                tp_label = tp_raw_label
            elif min_rev <= tp_count <= max_rev:
                tp_ok = True
                tp_label = f"PASS ({tp_count})"
            else:
                tp_ok = False
                tp_label = f"FAIL ({tp_count})"

            # 1 credit: Check ScamAdviser ONLY if Trustpilot passed!
            if tp_ok:
                sa_score, sa_label = check_scamadviser_serper(domain, serper_key)
            else:
                sa_score, sa_label = None, "Skipped (Saved Credit)"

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
