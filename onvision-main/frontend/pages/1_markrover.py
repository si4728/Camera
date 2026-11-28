"""마크로버 관리자용 화면 진입점.

URL: /markrover 로 독립 접근 가능(Streamlit 멀티페이지 기능). 온브랜딩
관리자 화면(app.py)과 완전히 분리되어 있어 마크로버 담당자에게는 이
페이지 주소만 전달하면 됨 - 첫 화면(선택 화면)이나 온브랜딩 화면으로
가는 경로 자체가 이 페이지에는 노출되지 않는다. 이 화면은 자체적으로
사이드바를 쓰지 않으므로(zone_editor.py가 st.sidebar를 안 씀) 사이드바
영역 자체를 완전히 숨긴다(빈 사이드바 여백만 남는 것 방지).
"""

import streamlit as st

st.set_page_config(page_title="OnVision - 마크로버", page_icon="🛡️", layout="wide")

# 사이드바 영역 자체(Streamlit이 자동으로 넣는 페이지 목록 포함)를 완전히 숨김 -
# 이 화면은 사이드바를 쓰지 않으므로, 빈 사이드바 여백만 남는 것도 함께 없앤다.
st.markdown(
    """
    <style>
    [data-testid="stSidebar"] { display: none !important; }
    [data-testid="stHeaderActionElements"] { display: none !important; }
    </style>
    """,
    unsafe_allow_html=True,
)

from views.markrover.zone_editor import render  # noqa: E402

render()
