import streamlit as st
import pandas as pd
from datetime import datetime
from core.db_models import Event, Selection, get_session

st.set_page_config(page_title="Sports Live Odds", layout="wide")
st.title("??? Sports Collecting Platform - Live Odds")

# ------------------------------------------------------------
# Helpers
# ------------------------------------------------------------
def _get_events(sport_filter):
    session = get_session()
    events = session.query(Event).filter(Event.status.in_(["SCHEDULED", "LIVE"])).all()
    if sport_filter != "All":
        events = [e for e in events if e.sport == sport_filter.lower()]
    data = []
    for e in events:
        data.append({
            "event_id": e.external_id,
            "sport": e.sport.upper(),
            "name": e.name or f"{e.home_team} vs {e.away_team}",
            "start_time": e.start_time.strftime("%Y-%m-%d %H:%M") if e.start_time else "TBA",
            "status": e.status,
        })
    return pd.DataFrame(data)

def _get_odds(event_id):
    session = get_session()
    rows = session.query(Selection).filter(Selection.event_id == event_id).all()
    odds = []
    for r in rows:
        odds.append({
            "bookmaker": r.bookmaker,
            "selection": r.selection_name,
            "odds": r.odds,
            "timestamp": r.updated_at.strftime("%H:%M:%S") if r.updated_at else "",
        })
    return odds

# ------------------------------------------------------------
# Main app
# ------------------------------------------------------------
def main():
    st.sidebar.header("Filters")
    sport = st.sidebar.selectbox("Sport", ["All", "NRL", "AFL", "UFC", "MLB", "NFL", "FIFA"])

    st.subheader("Upcoming & Live Events")
    events_df = _get_events(sport)

    if not events_df.empty:
        sel_event = st.dataframe(
            events_df,
            width="stretch",
            hide_index=True,
            selection_mode="single-row",
            on_select="rerun",
        )

        if sel_event.selection.rows:
            row_idx = sel_event.selection.rows[0]
            event_id = events_df.iloc[row_idx]["event_id"]
            odds = _get_odds(event_id)
            if odds:
                st.subheader("Odds Movement")
                chart_data = pd.DataFrame(odds)
                st.line_chart(chart_data, x="timestamp", y="odds", color="bookmaker")
                st.dataframe(chart_data, hide_index=True)
            else:
                st.info("No odds available yet for this event.")
    else:
        st.info("No events found for the selected filters.")

if __name__ == "__main__":
    main()
