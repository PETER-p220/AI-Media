# streamlit_app.py
import os
import json
import time
from pathlib import Path
from typing import List, Dict, Any

import streamlit as st
import requests
from dotenv import load_dotenv

# --------------------------- Config ---------------------------
load_dotenv()

API_URL = os.getenv("API_URL", "http://localhost:8000").rstrip("/")
UPLOADS_DIR = Path("uploads")
UPLOADS_DIR.mkdir(exist_ok=True)

st.set_page_config(page_title="Inventory Media", layout="wide")
st.title("Inventory Media Dashboard")

# --------------------------- Helpers ---------------------------
def api_get(endpoint: str, **params):
    try:
        resp = requests.get(f"{API_URL}{endpoint}", params=params, timeout=10)
        return resp
    except Exception as e:
        st.error(f"API unreachable: {e}")
        return None


def api_post(endpoint: str, data=None, json=None, files=None):
    try:
        resp = requests.post(f"{API_URL}{endpoint}", data=data, json=json, files=files, timeout=15)
        return resp
    except Exception as e:
        st.error(f"API error: {e}")
        return None


def format_bytes(size: int) -> str:
    for unit in ["B", "KB", "MB", "GB"]:
        if size < 1024:
            return f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} TB"


# --------------------------- Tabs ---------------------------
tab1, tab2, tab3, tab4 = st.tabs(["Upload Media", "View Media", "Check Inventory", "AI Assistant"])

# =============================================================
# TAB 1: Upload Media
# =============================================================
with tab1:
    st.subheader("Upload Image or Video for a Product")

    col1, col2 = st.columns([2, 1])
    with col1:
        product_id = st.text_input("Product ID", placeholder="e.g. PROD-123", key="upload_pid")
    with col2:
        st.write("")

    uploaded_file = st.file_uploader(
        "Choose file (image/video & videos only)",
        type=["png", "jpg", "jpeg", "gif", "mp4", "mov", "avi"],
        key="uploader"
    )

    if st.button("Upload to Backend", type="primary", use_container_width=True):
        if not product_id.strip():
            st.error("Product ID is required.")
        elif not uploaded_file:
            st.error("Please select a file.")
        else:
            with st.spinner("Uploading..."):
                # Prepare multipart form
                files = {
                    "file": (
                        uploaded_file.name,
                        uploaded_file.getvalue(),
                        uploaded_file.type
                    )
                }
                data = {"product_id": product_id.strip()}

                resp = api_post("/upload", data=data, files=files)

                if resp and resp.status_code == 200:
                    result = resp.json()
                    st.success("Uploaded successfully!")
                    st.json(result, expanded=False)
                elif resp:
                    st.error(f"Upload failed: {resp.status_code}")
                    try:
                        st.json(resp.json())
                    except:
                        st.code(resp.text)
                else:
                    st.warning("API offline. File saved locally only.")

            # Always save locally for fallback
            safe_name = f"{int(time.time())}_{product_id}_{uploaded_file.name}"
            local_path = UPLOADS_DIR / safe_name
            with open(local_path, "wb") as f:
                f.write(uploaded_file.getbuffer())
            st.info(f"Also saved locally: `{local_path.name}`")


# =============================================================
# TAB 2: View Media
# =============================================================
with tab2:
    st.subheader("Browse Media by Product")

    pid = st.text_input("Enter Product ID to view media", placeholder="PROD-123", key="view_pid")

    if st.button("Load Media", use_container_width=True):
        if not pid.strip():
            st.error("Enter a product ID.")
        else:
            with st.spinner("Fetching..."):
                resp = api_get(f"/media/{pid.strip()}")
                if resp and resp.status_code == 200:
                    data = resp.json()
                    media: List[Dict] = data.get("media", [])
                    if not media:
                        st.info(f"No media found for `{pid}`.")
                    else:
                        st.success(f"{data['count']} file(s) found")
                        for item in media:
                            with st.expander(f"{item['file_name']} — {item['file_type']}"):
                                col1, col2 = st.columns([1, 2])
                                with col1:
                                    st.write(f"**ID:** `{item['id']}`")
                                    st.write(f"**Uploaded:** {item['upload_time']}")
                                    st.write(f"**Path:** `{item['file_path']}`")
                                with col2:
                                    if item["file_type"].startswith("image/"):
                                        try:
                                            img_bytes = open(item["file_path"], "rb").read()
                                            st.image(img_bytes, use_column_width=True)
                                        except:
                                            st.warning("Image not accessible locally.")
                                    elif item["file_type"].startswith("video/"):
                                        try:
                                            video_bytes = open(item["file_path"], "rb").read()
                                            st.video(video_bytes)
                                        except:
                                            st.warning("Video not accessible.")
                else:
                    st.error("Failed to load media.")


# =============================================================
# TAB 3: Check Inventory
# =============================================================
with tab3:
    st.subheader("Product Inventory Lookup")

    inv_pid = st.text_input("Product ID", placeholder="PROD-123", key="inv_pid")
    if st.button("Check Stock", use_container_width=True):
        if not inv_pid.strip():
            st.error("Enter a product ID.")
        else:
            with st.spinner("Querying inventory..."):
                resp = api_get(f"/inventory/{inv_pid.strip()}")
                if resp and resp.status_code == 200:
                    result = resp.json()
                    st.success("Inventory Found")
                    st.markdown(f"**{result['product_id']}** → {result['inventory']}")
                else:
                    st.error("No inventory data or API error.")


# =============================================================
# TAB 4: AI Assistant (Any Question)
# =============================================================
with tab4:
    st.subheader("Ask the AI Anything")

    # Chat history
    if "messages" not in st.session_state:
        st.session_state.messages = []

    # Display chat
    for msg in st.session_state.messages:
        with st.chat_message(msg["role"]):
            st.markdown(msg["content"])

    # Input
    if prompt := st.chat_input("Ask about products, stock, media, or anything..."):
        # Add user message
        st.session_state.messages.append({"role": "user", "content": prompt})
        with st.chat_message("user"):
            st.markdown(prompt)

        # Call AI
        with st.chat_message("assistant"):
            with st.spinner("Thinking..."):
                resp = api_post("/chat", json={"input": prompt})
                if resp and resp.status_code == 200:
                    answer = resp.json().get("answer", "No response.")
                    st.markdown(answer)
                    st.session_state.messages.append({"role": "assistant", "content": answer})
                else:
                    error_msg = "AI is thinking too hard... try again."
                    if resp:
                        try:
                            error_msg = resp.json().get("detail", error_msg)
                        except:
                            error_msg = resp.text
                    st.error(error_msg)
                    st.session_state.messages.append({"role": "assistant", "content": f"*Error: {error_msg}*"})

# =============================================================
# Footer
# =============================================================
st.markdown("---")
st.caption(f"Connected to backend: `{API_URL}` • Local uploads: `{len(list(UPLOADS_DIR.iterdir()))}` files")