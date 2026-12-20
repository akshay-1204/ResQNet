from pathlib import Path

import folium
import streamlit as st
from streamlit_folium import st_folium

from components.top_navigation import render_top_navigation
from services.api_client import get_collection
from components.presentation import render_record_table
from components.page_access import require_page_user

st.set_page_config(page_title="Disaster Relief Map | ResQNet", page_icon="🗺️", layout="wide")
css = Path(__file__).resolve().parents[1] / "styles" / "dashboard.css"
if css.exists(): st.markdown(f"<style>{css.read_text(encoding='utf-8')}</style>", unsafe_allow_html=True)
user = require_page_user({"CITIZEN", "RELIEF_COORDINATOR", "ADMIN"}, portal_hint="Citizen")
role = str(user.get("role", "")).upper()
render_top_navigation()

st.title("Disaster Relief Map")
st.caption("Only verified GPS coordinates stored by FastAPI are shown.")
if st.session_state.get("low_bandwidth"):
    st.info("Low-bandwidth mode is on. Map tiles are hidden; use the data list below.")
disasters, disaster_error = get_collection("/disasters/")
shelters, shelter_error = get_collection("/shelters/")
requests_data, request_error = (get_collection("/relief-requests/") if role in {"ADMIN", "RELIEF_COORDINATOR"} else ([], None))
show_disasters, show_shelters, show_requests = st.columns(3)
with show_disasters: include_disasters = st.checkbox("Disasters", value=True)
with show_shelters: include_shelters = st.checkbox("Shelters", value=True)
with show_requests: include_requests = st.checkbox("Relief requests", value=role in {"ADMIN", "RELIEF_COORDINATOR"})

def has_gps(item):
    return item.get("latitude") is not None and item.get("longitude") is not None

points = [item for item in (disasters or []) + (shelters or []) + (requests_data or []) if has_gps(item)]
if points:
    center = [sum(item["latitude"] for item in points) / len(points), sum(item["longitude"] for item in points) / len(points)]
    zoom = 8
else:
    center, zoom = [20.5937, 78.9629], 5
relief_map = folium.Map(location=center, zoom_start=zoom, tiles="OpenStreetMap", control_scale=True)
if include_disasters:
    for disaster in disasters or []:
        if has_gps(disaster):
            center_point = [disaster["latitude"], disaster["longitude"]]
            folium.Marker(center_point, popup=f"{disaster['event_name']} ({disaster['severity']})", icon=folium.Icon(color="red", icon="warning-sign")).add_to(relief_map)
            for field, color, label in (("green_radius_km", "green", "GREEN outer boundary"), ("yellow_radius_km", "#e4ac27", "YELLOW outer boundary"), ("red_radius_km", "red", "RED outer boundary")):
                radius = disaster.get(field)
                if radius is not None and float(radius) > 0:
                    folium.Circle(center_point, radius=float(radius) * 1000, color=color, weight=2, fill=True, fill_opacity=0.08, tooltip=f"{label} · {float(radius):g} km · relative exposure only").add_to(relief_map)
if include_shelters:
    for shelter in shelters or []:
        if has_gps(shelter): folium.Marker([shelter["latitude"], shelter["longitude"]], popup=f"Shelter #{shelter['id']}: {shelter['name']} — {shelter['current_occupancy']}/{shelter['total_capacity']}", icon=folium.Icon(color="green", icon="home")).add_to(relief_map)
if include_requests:
    for request in requests_data or []:
        if has_gps(request): folium.Marker([request["latitude"], request["longitude"]], popup=f"Relief request #{request['id']}: {request['status']} / {request['priority']}", icon=folium.Icon(color="blue", icon="info-sign")).add_to(relief_map)
if not st.session_state.get("low_bandwidth"):
    st_folium(relief_map, width=None, height=520, returned_objects=[], key="resqnet_relief_map")
else:
    rows = []
    for layer_name, enabled, items in (("Disaster", include_disasters, disasters), ("Shelter", include_shelters, shelters), ("Relief request", include_requests, requests_data)):
        if enabled:
            rows.extend({"Type": layer_name, "Reference": item.get("public_reference_id", "—"), "Status": item.get("status", "—"), "Latitude": item.get("latitude"), "Longitude": item.get("longitude")} for item in (items or []))
    if rows:
        render_record_table(rows)
    else:
        st.info("No records are available for the selected layers.")
st.caption("Map tiles may be unavailable on low-bandwidth or offline connections. Exposure circles are relative zones, not a guarantee of danger or safety.")
a, b, c = st.columns(3)
a.metric("Mapped Disasters", "—" if disasters is None else sum(has_gps(item) for item in disasters))
b.metric("Mapped Shelters", "—" if shelters is None else sum(has_gps(item) for item in shelters))
c.metric("Geolocated Requests", "—" if requests_data is None else sum(has_gps(item) for item in requests_data))
for error in (disaster_error, shelter_error, request_error):
    if error: st.warning(error)
if not points: st.info("No verified GPS records are available for the selected layers. The neutral map does not represent an incident.")
