from pathlib import Path

import folium
import streamlit as st

from components.top_navigation import render_top_navigation
from services.api_client import get_collection, request_api
from components.page_access import require_page_user

st.set_page_config(page_title="Shelter Management | ResQNet", page_icon="🏠", layout="wide")
css = Path(__file__).resolve().parents[1] / "styles" / "dashboard.css"
if css.exists():
    st.markdown(f"<style>{css.read_text(encoding='utf-8')}</style>", unsafe_allow_html=True)
user = require_page_user({"CITIZEN", "RELIEF_COORDINATOR", "ADMIN", "SHELTER_MANAGER"}, portal_hint="Citizen")
role = str(user.get("role", "")).upper()
render_top_navigation()

shelters, error = get_collection("/shelters/")
st.title("Shelter Management Center")
st.caption("Shelter records and capacity come from the ResQNet API.")
active_shelters = [] if shelters is None else [item for item in shelters if item.get("status") == "ACTIVE"]
available_spaces = None if shelters is None else sum(max(0, item["total_capacity"] - item["current_occupancy"]) for item in active_shelters)
occupied = None if shelters is None else sum(item["current_occupancy"] for item in shelters)
full_count = None if shelters is None else sum(item["current_occupancy"] >= item["total_capacity"] for item in shelters)
for column, label, value in zip(st.columns(4), ["Registered", "Available Spaces", "Occupied", "At Capacity"], [None if shelters is None else len(shelters), available_spaces, occupied, full_count]):
    with column:
        st.metric(label, "—" if value is None else value)

directory_tab, map_tab, manage_tab = st.tabs(["Shelter Directory", "Shelter Map", "Coordination"])
with directory_tab:
    search = st.text_input("Filter by name or address")
    capacity_filter = st.selectbox("Availability", ["All", "Has space", "Near full", "Full", "Inactive"])
    if error:
        st.warning(error)
    elif not shelters:
        st.info("No shelters are registered.")
    else:
        visible = []
        for item in shelters:
            free = max(0, item["total_capacity"] - item["current_occupancy"])
            if search and search.casefold() not in f"{item['name']} {item['address']}".casefold():
                continue
            if capacity_filter == "Has space" and (item["status"] != "ACTIVE" or free == 0): continue
            if capacity_filter == "Near full" and not (free > 0 and item["current_occupancy"] / item["total_capacity"] >= 0.8): continue
            if capacity_filter == "Full" and free > 0: continue
            if capacity_filter == "Inactive" and item["status"] == "ACTIVE": continue
            visible.append({"Name": item["name"], "Address": item["address"], "Status": item["status"], "Capacity": item["total_capacity"], "Occupied": item["current_occupancy"], "Available": free})
        if visible: st.dataframe(visible, width="stretch", hide_index=True)
        else: st.info("No shelters match the selected filters.")
with map_tab:
    if error:
        st.warning(error)
    elif st.session_state.get("low_bandwidth"):
        st.info("Low-bandwidth mode is on. Shelter map tiles are hidden; use the directory to review current capacity.")
    else:
        located = [item for item in (shelters or []) if item.get("latitude") is not None and item.get("longitude") is not None]
        if located:
            center = [sum(item["latitude"] for item in located) / len(located), sum(item["longitude"] for item in located) / len(located)]
            map_view = folium.Map(location=center, zoom_start=8, control_scale=True)
            for item in located:
                free = max(0, item["total_capacity"] - item["current_occupancy"])
                folium.Marker([item["latitude"], item["longitude"]], popup=f"{item['name']} · {free} available · {item['status']}", icon=folium.Icon(color="green" if free else "red", icon="home")).add_to(map_view)
            from streamlit_folium import st_folium
            st_folium(map_view, height=480, returned_objects=[], key="shelter_map")
        else:
            st.info("No shelter records have GPS coordinates. No locations are invented.")
with manage_tab:
    if role not in {"ADMIN", "RELIEF_COORDINATOR", "SHELTER_MANAGER"}:
        st.info("Shelter management actions are limited to staff and shelter managers.")
    else:
        if role in {"ADMIN", "SHELTER_MANAGER"}:
            with st.expander("Register a shelter"):
                with st.form("create_shelter"):
                    name = st.text_input("Shelter name")
                    address = st.text_area("Address")
                    capacity = st.number_input("Total capacity", min_value=1, step=1)
                    facilities = st.text_input("Facilities, comma separated")
                    gps_enabled = st.checkbox("Add GPS coordinates")
                    latitude, longitude = None, None
                    if gps_enabled:
                        left, right = st.columns(2)
                        latitude = left.number_input("Latitude", min_value=-90.0, max_value=90.0, value=0.0)
                        longitude = right.number_input("Longitude", min_value=-180.0, max_value=180.0, value=0.0)
                    manager_id = int(user["id"]) if role == "SHELTER_MANAGER" else st.number_input("Manager user ID", min_value=1, step=1)
                    submitted = st.form_submit_button("Register shelter")
                if submitted:
                    payload = {"name": name.strip(), "address": address.strip(), "manager_id": manager_id, "total_capacity": int(capacity), "facilities": [part.strip() for part in facilities.split(",") if part.strip()] or None}
                    if gps_enabled: payload.update(latitude=latitude, longitude=longitude)
                    _, create_error = request_api("POST", "/shelters/", payload=payload)
                    if create_error: st.error(create_error)
                    else: st.success("Shelter registered."); st.rerun()
        manageable = [item for item in (shelters or []) if role == "ADMIN" or item.get("manager_id") == user.get("id")]
        if role == "SHELTER_MANAGER" and manageable:
            st.subheader("Update your shelter occupancy")
            selected = st.selectbox("Managed shelter", manageable, format_func=lambda item: f"#{item['id']} — {item['name']}")
            new_occupancy = st.number_input("Current occupancy", min_value=0, max_value=selected["total_capacity"], value=selected["current_occupancy"], step=1)
            if st.button("Save occupancy"):
                _, update_error = request_api("PATCH", f"/shelters/{selected['id']}/occupancy", payload={"current_occupancy": int(new_occupancy)})
                if update_error: st.error(update_error)
                else: st.success("Occupancy updated."); st.rerun()
        if role == "ADMIN" and shelters:
            st.subheader("Update shelter record")
            selected = st.selectbox("Shelter to edit", shelters, format_func=lambda item: f"#{item['id']} — {item['name']}")
            with st.form("edit_shelter"):
                new_name = st.text_input("Name", value=selected["name"])
                new_address = st.text_area("Address", value=selected["address"])
                new_capacity = st.number_input("Capacity", min_value=1, value=selected["total_capacity"])
                new_status = st.selectbox("Status", ["ACTIVE", "FULL", "INACTIVE", "CLOSED"], index=["ACTIVE", "FULL", "INACTIVE", "CLOSED"].index(selected["status"]))
                saved = st.form_submit_button("Save shelter")
            if saved:
                _, update_error = request_api("PUT", f"/shelters/{selected['id']}", payload={"name": new_name.strip(), "address": new_address.strip(), "total_capacity": int(new_capacity), "status": new_status})
                if update_error: st.error(update_error)
                else: st.success("Shelter updated."); st.rerun()
