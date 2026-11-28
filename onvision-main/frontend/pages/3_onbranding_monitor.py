"""온브랜딩 관리자용 조회 화면.

URL: /onbranding_monitor 으로 독립 접근 가능. 설정 화면(2_onbranding_settings.py)과
완전히 분리된 별도 페이지라, /markrover처럼 새로고침해도 이 페이지 그대로
유지된다.
"""

import streamlit as st

st.set_page_config(page_title="OnVision - 온브랜딩 조회", page_icon="🛡️", layout="wide")

st.markdown(
    """
    <style>
    [data-testid="stSidebarNav"] { display: none !important; }
    [data-testid="stHeaderActionElements"] { display: none !important; }
    </style>
    """,
    unsafe_allow_html=True,
)

with st.sidebar:
    st.markdown("### 온브랜딩 관리자")
    st.divider()

    if st.button("설정", use_container_width=True, key="nav_settings"):
        st.switch_page("pages/2_onbranding_settings.py")
    st.button("조회", use_container_width=True, type="primary", disabled=True, key="nav_monitor")

    st.divider()
    if st.button("← 메인으로", use_container_width=True, key="onbranding_go_home"):
        st.switch_page("app.py")

from views.admin.monitor import render  # noqa: E402

render()
