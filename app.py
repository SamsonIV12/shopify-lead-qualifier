import streamlit as st
import dns.resolver
from curl_cffi import requests
from playwright.sync_api import sync_playwright
import pandas as pd
import re
import os
import shutil

os.environ.setdefault("DISPLAY", ":0")

st.set_page_config(page_title="D2C Shopify Lead Qualifier", layout="wide")
st.title("🎯 Automated D2C Shopify Lead Qualifier")
st.write("Paste URLs—or copy/paste raw text straight from Meta Ad Library. Duplicates are removed automatically.")

def get_brave_launch_config():
    for name in ["brave-browser", "brave"]:
        found = shutil.which(name)
        if found:
            return found, []
    for p in ["/usr/bin/brave-browser", "/usr/bin/brave", "/snap/bin/brave"]:
        if os.path.exists(p):
            return p, []
    flatpak_bin = "/var/lib/flatpak/app/com.brave.Browser/current/active/files/brave/brave"
    user_flatpak_bin = os.path.expanduser("~/.local/share/flatpak/app/com.brave.Browser/current/active/files/brave/brave")
    for fp in [flatpak_bin, user_flatpak_bin]:
        if os.path.exists(fp):
            return fp, ["--no-sandbox"]
    return None, []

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
        resp = requests.get(f"https://{domain}", impersonate="chrome", timeout=10, allow_redirects=True, verify=False)
        html = resp.text.lower()
        server_header = str(resp.headers).lower()
        if "cdn." + "shopify.com" in html or "shopify.theme" in html or "shopify" in server_header:
            return True
        p_resp = requests.get(f"https://{domain}/products.json?limit=1", impersonate="chrome", timeout=6, verify=False)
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

def wait_for_cloudflare(page, max_wait=120):
    for _ in range(max_wait):
        title = page.title().lower()
        body = page.inner_text("body").lower()
        if "just a moment" in title or "verifying you are human" in body or "checking your browser" in body:
            page.wait_for_timeout(1000)
        else:
            break
    page.wait_for_timeout(1500)

def check_with_brave(page, domain):
    tp_host = "".join(["www.", "trust", "pilot", ".com"])
    sa_host = "".join(["www.", "scam", "adviser", ".com"])

    # 1. Trustpilot via Brave
    tp_count = 0
    try:
        page.goto(f"https://{tp_host}/review/{domain}", timeout=30000, wait_until="domcontentloaded")
        wait_for_cloudflare(page)
        # Wait up to 14s for reviewCount JSON to finish rendering
        for _ in range(30):
            if '"reviewCount"' in page.content() or "Page not found" in page.content():
                break
            page.wait_for_timeout(1000)

        html = page.content()
        if "Page not found" not in html and "404" not in page.title():
            match = re.search(r'"reviewCount"\s*:\s*"?(\d+)"?', html)
            if match:
                tp_count = int(match.group(1))
            else:
                text = page.inner_text("body")
                t_match = re.search(r'([\d,.]+)\s*([kKmM])?\s+(?:total\s+)?reviews?', text, re.IGNORECASE)
                if t_match:
                    num = float(t_match.group(1).replace(",", ""))
                    suf = (t_match.group(2) or "").lower()
                    if suf == "k": num *= 1000
                    elif suf == "m": num *= 1000000
                    tp_count = int(num)
    except Exception:
        tp_count = -1

    # 2. ScamAdviser via Brave
    sa_score = None
    sa_label = "Manual Check"
    try:
        page.goto(f"https://{sa_host}/check-website/{domain}", timeout=30000, wait_until="domcontentloaded")
        wait_for_cloudflare(page)
        page.evaluate("window.scrollBy(0, 500)")
        page.wait_for_timeout(2000)
        text = page.inner_text("body")

        # Match specifically after the main domain heading ("Why does domain have... ScamAdviser Trust Score 87")
        m = re.search(rf'Why does\s+{re.escape(domain)}.*?Trust\s*Score\s+(\d{{1,3}})', text, re.IGNORECASE | re.DOTALL)
        if not m:
            m = re.search(r'ScamAdviser\s+Trust\s*Score\s+(\d{1,3})', text, re.IGNORECASE)
        if m:
            val = int(m.group(1))
            if 0 <= val <= 100:
                sa_score = val
                sa_label = f"{'PASS' if val >= 85 else 'FAIL'} ({val}%)"
    except Exception:
        pass

    return sa_score, sa_label, tp_count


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
    brave_path, extra_args = get_brave_launch_config()
    if not domains:
        st.warning("No website domains found in your pasted text.")
    elif not brave_path:
        st.error("Brave browser not found.")
    else:
        st.info(f"Found {len(domains)} unique websites. Checking now...")
        results = []
        progress = st.progress(0)
        status_text = st.empty()

        with sync_playwright() as p:
            doh_url = "https://" + "dns.google" + "/dns-query"
            profile_dir = "/home/amanuel/lead_finder/brave_profile"
            context = p.chromium.launch_persistent_context(
                user_data_dir=profile_dir,
                executable_path=brave_path,
                headless=False,
                args=extra_args + [
                    "--dns-over-https-mode=secure",
                    f"--dns-over-https-templates={doh_url}",
                    "--disable-blink-features=AutomationControlled"
                ]
            )
            page = context.pages[0] if context.pages else context.new_page()
            for idx, domain in enumerate(domains):
                status_text.text(f"Checking ({idx+1}/{len(domains)}): {domain}...")
                is_shopify = check_shopify(domain)
                if not is_shopify:
                    progress.progress((idx + 1) / len(domains))
                    continue

                mx_pass, mx_label = check_mx(domain)
                sa_score, sa_label, tp_count = check_with_brave(page, domain)

                if tp_count == -1:
                    tp_ok = False
                    tp_label = "Timeout / Blocked"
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

            context.close()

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
            st.dataframe(df, width="stretch")
            st.download_button(
                label="📥 Download Results (CSV)",
                data=df.to_csv(index=False).encode("utf-8"),
                file_name="verified_dtc_shopify_leads.csv",
                mime="text/csv"
            )

