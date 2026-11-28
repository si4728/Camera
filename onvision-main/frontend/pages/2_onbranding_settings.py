"""온브랜딩 관리자용 설정 화면.

URL: /onbranding_settings 으로 독립 접근 가능. 조회 화면(3_onbranding_monitor.py)과
완전히 분리된 별도 페이지라, /markrover처럼 새로고침해도 이 페이지 그대로
유지된다(같은 페이지 안에서 쿼리 파라미터로 탭을 관리하는 방식은 이 Streamlit
버전+멀티페이지 조합에서 새로고침 시 초기화되는 문제가 있어 이 방식으로 대체함).
"""

import streamlit as st

st.set_page_config(page_title="OnVision - 온브랜딩 설정", page_icon="🛡️", layout="wide")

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

    st.button("설정", use_container_width=True, type="primary", disabled=True, key="nav_settings")
    if st.button("조회", use_container_width=True, key="nav_monitor"):
        st.switch_page("pages/3_onbranding_monitor.py")

    st.divider()
    if st.button("← 메인으로", use_container_width=True, key="onbranding_go_home"):
        st.switch_page("app.py")

from views.admin.settings import render  # noqa: E402

render()
