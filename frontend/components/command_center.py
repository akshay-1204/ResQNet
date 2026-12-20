"""Live coordinator command center backed only by FastAPI data."""

from collections import Counter
from html import escape
from typing import Any

import streamlit as st

from services.api_client import get_collection
from components.presentation import render_record_table


DATASETS = {
    "citizens": "/citizens/", "disasters": "/disasters/", "requests": "/relief-requests/",
    "volunteers": "/volunteers/", "vehicles": "/vehicles/", "shelters": "/shelters/",
    "inventory": "/inventory/", "approvals": "/approvals/pending", "allocations": "/allocations/",
    "agent_runs": "/agent-runs/",
}

REQUEST_QUEUE_STATUSES = {
    "SUBMITTED",
    "PENDING",
    "UNDER_REVIEW",
    "PENDING_ANALYSIS",
    "MANUAL_REVIEW",
    "AWAITING_APPROVAL",
}


def load_dashboard_data(*, include_user_accounts: bool = False) -> tuple[dict[str, list[dict[str, Any]] | None], dict[str, str]]:
    """Load sources independently so one unavailable service does not hide other data."""
    datasets: dict[str, list[dict[str, Any]] | None] = {}
    errors: dict[str, str] = {}
    for name, path in DATASETS.items():
        items, error = get_collection(path)
        datasets[name] = items
        if error:
            errors[name] = error
    if include_user_accounts:
        accounts, error = get_collection("/users/")
        datasets["user_accounts"] = accounts
        if error:
            errors["user_accounts"] = error
    return datasets, errors


def count_where(items: list[dict[str, Any]] | None, field: str, values: set[str]) -> int | None:
    return None if items is None else sum(str(item.get(field, "")).upper() in values for item in items)


def metric_card(label: str, value: int | None, color: str) -> None:
    display_value = "—" if value is None else str(value)
    st.markdown(
        f"<div class='rq-kpi' style='background:{color}'><div class='rq-kpi-name'>{escape(label)}</div><div class='rq-kpi-value'>{escape(display_value)}</div></div>",
        unsafe_allow_html=True,
    )


def render_count_chart(title: str, items: list[dict[str, Any]] | None, field: str) -> None:
    st.subheader(title)
    if items is None:
        st.info("This data is unavailable with the current backend connection or permissions.")
        return
    counts = Counter(str(item.get(field) or "UNSPECIFIED").upper() for item in items)
    if not counts:
        st.info("No records are available yet.")
        return
    st.bar_chart(dict(sorted(counts.items())), horizontal=True)


def render_command_center(user: dict[str, Any]) -> None:
    is_admin = str(user.get("role", "")).upper() == "ADMIN"
    datasets, api_errors = load_dashboard_data(include_user_accounts=is_admin)
    requests, disasters = datasets["requests"], datasets["disasters"]
    volunteers, vehicles = datasets["volunteers"], datasets["vehicles"]
    shelters, inventory, allocations = datasets["shelters"], datasets["inventory"], datasets["allocations"]
    st.markdown("""
    <style>
    .rq-hero {background:linear-gradient(112deg,#d9efff,#eef8ff 60%,#ffe6c3);padding:34px 38px;border-radius:20px;border:1px solid #c9e4f6;margin-bottom:14px}
    .rq-hero h1 {color:#092d65;font-size:clamp(28px,3vw,42px);line-height:1.18;margin:0 0 14px}.rq-hero p {color:#325678;font-size:16px;max-width:720px}
    .rq-kpi {border-radius:15px;border:1px solid rgba(31,74,128,.12);padding:15px;min-height:105px;box-shadow:0 4px 14px rgba(10,40,90,.06);margin-bottom:10px}
    .rq-kpi-name {color:#123768;font-size:13px;font-weight:750}.rq-kpi-value {color:#092d65;font-size:30px;font-weight:850;margin-top:12px}
    </style><div class="rq-hero"><h1>Operations Command Center</h1><p>Live operational data from the ResQNet API. AI recommendations remain advisory until an authorized human approves an allocation.</p></div>
    """, unsafe_allow_html=True)
    st.caption(f"Signed in as {user.get('role', 'authorized staff').replace('_', ' ').title()}.")
    available_resources = None if inventory is None else sum(int(item.get("available_quantity", 0)) > 0 for item in inventory)
    available_shelters = None if shelters is None else sum(item.get("status") == "ACTIVE" and item.get("current_occupancy", 0) < item.get("total_capacity", 0) for item in shelters)
    kpis = [
        (
            "Registered Citizens",
            count_where(datasets.get("user_accounts"), "role", {"CITIZEN"})
            if is_admin
            else (None if datasets["citizens"] is None else len(datasets["citizens"])),
            "#dff2ff",
        ),
        ("Active Disasters", count_where(disasters, "status", {"ACTIVE"}), "#fff0e4"),
        ("Relief Requests", None if requests is None else len(requests), "#edf4ff"),
        ("Pending Requests", count_where(requests, "status", REQUEST_QUEUE_STATUSES), "#fff6d7"),
        ("High-priority Requests", count_where(requests, "priority", {"HIGH", "CRITICAL"}), "#fee2e2"),
        ("Volunteers marked available", count_where(volunteers, "availability_status", {"AVAILABLE"}), "#e4f8e6"),
        ("Available Vehicles", count_where(vehicles, "availability_status", {"AVAILABLE"}), "#e2f9f8"),
        ("Available Shelters", available_shelters, "#e4f8e6"),
        ("Available Resources", available_resources, "#f0e8ff"),
        ("Pending Approvals", None if datasets["approvals"] is None else len(datasets["approvals"]), "#fff6d7"),
        ("Active Allocations", count_where(allocations, "status", {"APPROVED", "IN_PROGRESS"}), "#e1f3ff"),
        ("Completed Allocations", count_where(allocations, "status", {"COMPLETED"}), "#e8f8e8"),
    ]
    for start in range(0, len(kpis), 4):
        for column, (label, value, color) in zip(st.columns(4), kpis[start:start + 4]):
            with column:
                metric_card(label, value, color)
    charts_left, charts_right = st.columns(2)
    with charts_left:
        render_count_chart("Requests by Status", requests, "status")
        render_count_chart("Disaster Severity", disasters, "severity")
        render_count_chart("Volunteer Availability", volunteers, "availability_status")
    with charts_right:
        render_count_chart("Requests by Priority", requests, "priority")
        render_count_chart("Allocation Overview", allocations, "status")
        render_count_chart("Agent Execution Status", datasets["agent_runs"], "execution_status")
    lower_left, lower_right = st.columns(2)
    with lower_left:
        st.subheader("Shelter Occupancy")
        if shelters is None: st.info("Shelter data is unavailable.")
        elif not shelters: st.info("No shelters are registered.")
        else: st.dataframe([{"Shelter": s["name"], "Occupied": s["current_occupancy"], "Capacity": s["total_capacity"], "Status": s["status"]} for s in shelters], hide_index=True, width="stretch")
    with lower_right:
        st.subheader("Resource Availability")
        if inventory is None: st.info("Inventory data is unavailable.")
        elif not inventory: st.info("No inventory records are available.")
        else: st.dataframe([{"Resource": i.get("resource_name", "Resource"), "Available": i["available_quantity"], "Reserved": i["reserved_quantity"]} for i in inventory], hide_index=True, width="stretch")
    st.subheader("Recent Operational Activity")
    agent_runs = datasets["agent_runs"]
    if agent_runs is None: st.info("Agent execution data is unavailable.")
    elif not agent_runs: st.info("No agent executions have been recorded.")
    else: render_record_table(agent_runs[:10])
    if api_errors:
        with st.expander("API access details"):
            for name, error in api_errors.items(): st.caption(f"{name.replace('_', ' ').title()}: {error}")
