from pathlib import Path

import streamlit as st

from components.top_navigation import render_top_navigation
from services.api_client import get_collection, request_api

st.set_page_config(page_title="Resource Management | ResQNet", page_icon="📦", layout="wide")
css = Path(__file__).resolve().parents[1] / "styles" / "dashboard.css"
if css.exists(): st.markdown(f"<style>{css.read_text(encoding='utf-8')}</style>", unsafe_allow_html=True)
render_top_navigation()
role = str((st.session_state.get("user") or {}).get("role", "")).upper()
if not st.session_state.get("token") or role not in {"ADMIN", "RELIEF_COORDINATOR"}:
    st.error("Resource management requires authorized relief staff access.")
    st.stop()
resources, resources_error = get_collection("/resources/")
inventory, inventory_error = get_collection("/inventory/")
st.title("Resource and Inventory Management")
c1, c2, c3 = st.columns(3)
c1.metric("Resource Types", "—" if resources is None else len(resources))
c2.metric("Available Units", "—" if inventory is None else sum(item["available_quantity"] for item in inventory))
c3.metric("Reserved Units", "—" if inventory is None else sum(item["reserved_quantity"] for item in inventory))
resources_tab, inventory_tab, admin_tab = st.tabs(["Resources", "Inventory", "Administration"])
with resources_tab:
    if resources_error: st.warning(resources_error)
    elif not resources: st.info("No resource types have been created.")
    else: st.dataframe(resources, hide_index=True, use_container_width=True)
with inventory_tab:
    if inventory_error: st.warning(inventory_error)
    elif not inventory: st.info("No inventory records have been created.")
    else: st.dataframe(inventory, hide_index=True, use_container_width=True)
with admin_tab:
    if role != "ADMIN":
        st.info("Only administrators can create resource and inventory records.")
    else:
        create_resource, update_inventory = st.columns(2)
        with create_resource:
            st.subheader("Create resource type")
            with st.form("create_resource"):
                name = st.text_input("Name")
                category = st.text_input("Category")
                unit = st.text_input("Unit", help="For example: packets, litres, kits")
                description = st.text_area("Description")
                submitted = st.form_submit_button("Create resource")
            if submitted:
                _, error = request_api("POST", "/resources/", payload={"resource_name": name.strip(), "category": category.strip(), "unit": unit.strip(), "description": description.strip() or None})
                if error: st.error(error)
                else: st.success("Resource type created."); st.rerun()
        with update_inventory:
            st.subheader("Update inventory quantities")
            if not inventory:
                st.info("Create an inventory record through the existing API before updating it.")
            else:
                inventory_id = st.selectbox("Inventory record", [item["id"] for item in inventory])
                item = next(record for record in inventory if record["id"] == inventory_id)
                with st.form("update_inventory"):
                    available = st.number_input("Available quantity", min_value=0, value=item["available_quantity"])
                    reserved = st.number_input("Reserved quantity", min_value=0, value=item["reserved_quantity"])
                    saved = st.form_submit_button("Save quantities")
                if saved:
                    _, error = request_api("PUT", f"/inventory/{inventory_id}", payload={"available_quantity": available, "reserved_quantity": reserved})
                    if error: st.error(error)
                    else: st.success("Inventory updated."); st.rerun()
        st.subheader("Create inventory record")
        with st.form("create_inventory"):
            organization_id = st.number_input("Organization ID", min_value=1, step=1)
            resource_id = st.number_input("Resource ID", min_value=1, step=1)
            quantity = st.number_input("Initial available quantity", min_value=0, step=1)
            create_inventory = st.form_submit_button("Create inventory")
        if create_inventory:
            _, error = request_api("POST", "/inventory/", payload={"organization_id": int(organization_id), "resource_id": int(resource_id), "available_quantity": int(quantity), "reserved_quantity": 0})
            if error: st.error(error)
            else: st.success("Inventory created."); st.rerun()
