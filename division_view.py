"""Division pool play and playoff views."""
import sqlite3
from contextlib import closing
import re

import altair as alt
import pandas as pd
import streamlit as st

import database


def _load_matches(division_name, favorite_team=None):
    try:
        with closing(sqlite3.connect(database.DB_PATH)) as conn:
            conn.row_factory = sqlite3.Row
            games = conn.execute("""
                SELECT g.game_code,g.stage,g.round_name,p.name pool_name,
                       ta.name team_a,tb.name team_b,g.score_a,g.score_b,
                       CASE WHEN f.field_id IS NULL THEN 'Location TBD'
                            ELSE v.name || ' · ' || f.name END venue,
                       g.game_time,g.status,d.playoff_game_length_minutes,
                       g.source_type_a,g.source_pool_a_id,g.source_rank_a,g.source_game_a_id,g.source_outcome_a,
                       g.source_type_b,g.source_pool_b_id,g.source_rank_b,g.source_game_b_id,g.source_outcome_b,
                       pa.name pool_a,pb.name pool_b,sa.game_code source_code_a,sb.game_code source_code_b
                FROM games_vw g JOIN divisions d ON d.division_id=g.division_id
                LEFT JOIN pools p ON p.pool_id=g.pool_id
                LEFT JOIN teams ta ON ta.team_id=g.team_a_id
                LEFT JOIN teams tb ON tb.team_id=g.team_b_id
                LEFT JOIN fields f ON f.field_id=g.field_id
                LEFT JOIN venues v ON v.venue_id=f.venue_id
                LEFT JOIN pools pa ON pa.pool_id=g.source_pool_a_id
                LEFT JOIN pools pb ON pb.pool_id=g.source_pool_b_id
                LEFT JOIN games sa ON sa.game_id=g.source_game_a_id
                LEFT JOIN games sb ON sb.game_id=g.source_game_b_id
                WHERE lower(d.name)=lower(?) ORDER BY g.game_time,g.game_code
            """, (division_name,)).fetchall()

        rows = []
        for g in games:
            def participant(team, kind, pool, rank, source, outcome):
                if team:
                    return team
                if kind == "pool_position" and pool:
                    return f"{pool} · entry {rank}"
                if kind == "pool_rank" and pool:
                    suffix = "th" if 10 <= rank % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(rank % 10, "th")
                    return f"{pool} · {rank}{suffix}"
                if kind == "game_result" and source:
                    return f"{outcome.title()} of {source}"
                return "TBD"

            team_a = participant(g["team_a"], g["source_type_a"], g["pool_a"], g["source_rank_a"], g["source_code_a"], g["source_outcome_a"])
            team_b = participant(g["team_b"], g["source_type_b"], g["pool_b"], g["source_rank_b"], g["source_code_b"], g["source_outcome_b"])
            if favorite_team:
                if g["team_a"] == favorite_team.get("name"):
                    team_a = f"★ {team_a}"
                if g["team_b"] == favorite_team.get("name"):
                    team_b = f"★ {team_b}"
            score = "—"
            if g["score_a"] is not None and g["score_b"] is not None:
                score = f"{g['score_a']}–{g['score_b']}"
            rows.append({
                "Stage": g["stage"], "Location": g["venue"], "Time": g["game_time"] or "Time TBD",
                "Game": g["game_code"], "Team A": team_a, "Team B": team_b,
                "Matchup": f"{team_a} vs {team_b}", "Score": score,
                "Status": g["status"],
                "Favorite": bool(favorite_team and favorite_team.get("name") in (g["team_a"], g["team_b"])),
                "_duration_minutes": g["playoff_game_length_minutes"],
                "_source_code_a": g["source_code_a"], "_source_outcome_a": g["source_outcome_a"],
                "_source_code_b": g["source_code_b"], "_source_outcome_b": g["source_outcome_b"],
            })
        return pd.DataFrame(rows)
    except sqlite3.Error:
        return pd.DataFrame()


def _render_games(matches, stage, division_name):
    games = matches[matches["Stage"].str.casefold() == stage.casefold()].copy() if not matches.empty else matches
    if games.empty:
        label = "pool games" if stage == "Pool" else "playoff games"
        st.info(f"No {label} are scheduled for this division yet.")
        return

    games["_sort_time"] = pd.to_datetime(games["Time"], errors="coerce")
    games = games.sort_values(["_sort_time", "Time", "Game"], na_position="last")

    def field_order(location):
        field_name = str(location).rsplit(" · ", 1)[-1].strip()
        number = re.search(r"(\d+)\D*$", field_name)
        if number:
            return (0, int(number.group(1)), field_name.casefold(), str(location).casefold())
        return (1, 0, field_name.casefold(), str(location).casefold())

    locations = sorted(games["Location"].dropna().unique(), key=field_order)
    for location in locations:
        location_games = games[games["Location"] == location]
        st.subheader(location)
        display_columns = ["Time", "Game", "Matchup", "Score", "Status"]
        table = location_games[display_columns]
        favorite_indices = set(location_games.index[location_games["Favorite"]])

        def highlight_favorite(row):
            if row.name in favorite_indices:
                return ["background-color: #fff2cc; color: #1b1b1b; font-weight: 600"] * len(row)
            return [""] * len(row)

        st.dataframe(
            table.style.apply(highlight_favorite, axis=1),
            hide_index=True,
            width="stretch",
            alt=f"{division_name} {stage.lower()} schedule at {location}",
        )


def _render_playoff_timeline(matches, division_name):
    """Show scheduled playoff games grouped by code with result-flow connectors."""
    if matches.empty:
        st.info("No playoff games are scheduled for this division yet.")
        return
    games = matches[matches["Stage"].str.casefold() == "playoff"].copy()
    games["_start"] = pd.to_datetime(games["Time"], errors="coerce")
    games["_group"] = games["Game"].astype(str).str[:3]
    games["_duration_minutes"] = pd.to_numeric(games["_duration_minutes"], errors="coerce")
    games["_day"] = games["_start"].dt.date
    games["_end"] = games["_start"] + pd.to_timedelta(games["_duration_minutes"], unit="m")
    games["_mid"] = games["_start"] + (games["_end"] - games["_start"]) / 2

    scheduled = games[games["_start"].notna() & games["_duration_minutes"].gt(0)].copy()
    if scheduled.empty:
        st.info("Set a date, start time, and playoff game duration to see the timeline.")
        _render_games(matches, "Playoff", division_name)
        return

    days = sorted(scheduled["_day"].dropna().unique())
    selected_day = st.selectbox(
        "Schedule date", days, format_func=lambda day: day.strftime("%A, %B %d, %Y"),
        key=f"playoff_timeline_date_{division_name}",
    )
    day_games = scheduled[scheduled["_day"] == selected_day].copy()
    lane_pairs = set(zip(day_games["_group"], day_games["Location"]))

    def field_sort_key(location):
        field_name = str(location).rsplit(" · ", 1)[-1].strip()
        number = re.search(r"(\d+)\D*$", field_name)
        if number:
            return (0, int(number.group(1)), field_name.casefold(), str(location).casefold())
        return (1, 0, field_name.casefold(), str(location).casefold())

    lane_pairs = sorted(
        lane_pairs,
        key=lambda item: (item[0].casefold(), field_sort_key(item[1])),
    )
    lanes = [f"{group} · {location}" for group, location in lane_pairs]
    lane_by_pair = {
        pair: f"{pair[0]} · {pair[1]}" for pair in lane_pairs
    }
    day_games["_lane"] = [lane_by_pair[(row["_group"], row["Location"])] for _, row in day_games.iterrows()]
    day_games["_lane"] = pd.Categorical(day_games["_lane"], categories=lanes, ordered=True)

    game_by_code = day_games.set_index("Game", drop=False)
    connector_rows = []
    for _, target in day_games.iterrows():
        for side in ("a", "b"):
            source_code = target[f"_source_code_{side}"]
            outcome = target[f"_source_outcome_{side}"]
            if not source_code or outcome not in ("winner", "loser") or source_code not in game_by_code.index:
                continue
            source = game_by_code.loc[source_code]
            if isinstance(source, pd.DataFrame):
                source = source.iloc[0]
            if source["_start"] >= target["_start"]:
                continue
            connector_id = f"{source_code}-{outcome}-{target['Game']}-{side}"
            connector_rows.extend([
                {"Connector": connector_id, "Outcome": outcome.title(), "Time": source["_end"], "Lane": source["_lane"]},
                {"Connector": connector_id, "Outcome": outcome.title(), "Time": target["_start"], "Lane": target["_lane"]},
            ])

    timeline_x = alt.X("_start:T", title="Time", axis=alt.Axis(format="%I:%M %p", labelAngle=0))
    timeline_y = alt.Y("_lane:N", title="Game group · field", sort=lanes)
    schedule = alt.Chart(day_games).encode(
        x=timeline_x,
        x2=alt.X2("_end:T"),
        y=timeline_y,
    )
    layers = []
    if connector_rows:
        connectors = pd.DataFrame(connector_rows)
        color = alt.Color(
            "Outcome:N", title="Advances", scale=alt.Scale(
                domain=["Winner", "Loser"], range=["#16835d", "#c34a36"]
            ),
        )
        path = alt.Chart(connectors).mark_line(strokeWidth=2, opacity=0.85).encode(
            x=alt.X("Time:T", axis=alt.Axis(format="%I:%M %p", labelAngle=0)),
            y=alt.Y("Lane:N", sort=lanes),
            detail="Connector:N", order="Time:T", color=color,
            tooltip=["Outcome:N", "Connector:N"],
        )
        layers.append(path)

    blocks = schedule.mark_rect(
        height=58, cornerRadius=4, fill="#dce8f2", stroke="#52718a", strokeWidth=1,
    ).encode(
        tooltip=[
            alt.Tooltip("Game:N", title="Game"), alt.Tooltip("Time:T", title="Start", format="%I:%M %p"),
            alt.Tooltip("_duration_minutes:Q", title="Duration (min)"),
            alt.Tooltip("Location:N", title="Field"), alt.Tooltip("Matchup:N"),
            alt.Tooltip("Score:N"), alt.Tooltip("Status:N"),
        ],
    )
    team_a = alt.Chart(day_games).mark_text(
        dy=-10, fontSize=10, color="#1b1b1b", limit=280,
    ).encode(
        x=alt.X("_mid:T", title="Time", axis=alt.Axis(format="%I:%M %p", labelAngle=0)),
        y=timeline_y, text="Team A:N",
    )
    team_b = alt.Chart(day_games).mark_text(
        dy=10, fontSize=10, color="#1b1b1b", limit=280,
    ).encode(
        x=alt.X("_mid:T", title="Time", axis=alt.Axis(format="%I:%M %p", labelAngle=0)),
        y=timeline_y, text="Team B:N",
    )
    game_labels = alt.Chart(day_games).mark_text(
        align="left", dx=5, dy=-31, fontSize=9, fontWeight="bold", color="#334b5c",
    ).encode(
        x=alt.X("_start:T", title="Time", axis=alt.Axis(format="%I:%M %p", labelAngle=0)),
        y=timeline_y, text="Game:N",
    )
    layers.extend([blocks, team_a, team_b, game_labels])
    chart = alt.layer(*layers).properties(
        height=max(200, 88 * len(lanes)),
    ).configure_view(stroke=None)
    st.altair_chart(
        chart, width="stretch",
        alt=f"{division_name} playoff game durations by start time, grouped by game code prefix and field, with winner and loser connectors",
    )

    unscheduled = games[games["_start"].isna() | games["_duration_minutes"].isna()]
    if not unscheduled.empty:
        st.caption("Games without a date, start time, or configured playoff duration are listed below.")
        _render_games(unscheduled.drop(columns=["_start", "_group", "_day", "_end", "_mid"], errors="ignore"), "Playoff", division_name)


def _render_pool_tables(division_name, favorite_team=None):
    with closing(sqlite3.connect(database.DB_PATH)) as conn:
        standings = pd.read_sql_query("""
            SELECT p.name AS pool, v.position, v.team_name AS team,
                   v.wins, v.losses, v.goal_differential, v.final_rank
            FROM pool_members_vw v JOIN pools p ON p.pool_id=v.pool_id
            JOIN divisions d ON d.division_id=p.division_id
            WHERE lower(d.name)=lower(?) ORDER BY p.name,v.position
        """, conn, params=(division_name,))

    if standings.empty:
        st.info("No pool members have been assigned yet.")
        return
    pools = list(standings.groupby("pool", sort=False))
    for start in range(0, len(pools), 4):
        pool_row = pools[start:start + 4]
        columns = st.columns(len(pool_row))
        for column, (pool, rows) in zip(columns, pool_row):
            with column:
                st.subheader(pool)
                favorite_rows = [
                    bool(favorite_team and row.team == favorite_team.get("name"))
                    for row in rows.itertuples()
                ]
                table = pd.DataFrame({
                    "Position · Team": [
                        f"{'★ ' if is_favorite else ''}{row.position}. {row.team or 'TBD'}"
                        for row, is_favorite in zip(rows.itertuples(), favorite_rows)
                    ],
                    "W-L (GD), Rank": [
                        f"{row.wins}-{row.losses} ({row.goal_differential:+d}), "
                        f"{int(row.final_rank) if pd.notna(row.final_rank) else '—'}"
                        for row in rows.itertuples()
                    ],
                })
                favorite_indices = {index for index, is_favorite in enumerate(favorite_rows) if is_favorite}

                def highlight_favorite(row):
                    if row.name in favorite_indices:
                        return ["background-color: #fff2cc; color: #1b1b1b; font-weight: 600"] * len(row)
                    return [""] * len(row)

                st.dataframe(
                    table.style.apply(highlight_favorite, axis=1),
                    hide_index=True,
                    width="stretch",
                    alt=f"{pool} standings",
                )


def render_division(division_name):
    st.title(division_name)
    favorite_division = st.session_state.get("favorite_division")
    favorite_team = st.session_state.get("favorite_team")
    if favorite_division:
        st.caption(f"Your favorite: {favorite_division}" + (f" · {favorite_team['name']}" if favorite_team else ""))

    active_favorite = favorite_team if favorite_division == division_name else None
    matches = _load_matches(division_name, active_favorite)
    pool_play, playoffs = st.tabs(["Pool play", "Playoffs"])
    with pool_play:
        _render_pool_tables(division_name, active_favorite)
        st.divider()
        st.subheader("Pool play schedule")
        _render_games(matches, "Pool", division_name)
    with playoffs:
        st.subheader("Playoff schedule")
        view = st.segmented_control(
            "Playoff schedule view", ["Timeline", "List"], default="Timeline",
            key=f"playoff_schedule_view_{division_name}",
        )
        if view == "Timeline":
            st.caption("Rows are grouped by game-code prefix and field. Bars span the configured game duration and show both teams; green lines follow winners and red lines follow losers.")
            _render_playoff_timeline(matches, division_name)
        else:
            _render_games(matches, "Playoff", division_name)
