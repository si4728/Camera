"""OnVision frontend (Streamlit) 진입점 - 마크로버 전용 첫 화면.

이 첫 화면은 마크로버 관리자용(/markrover)으로 가는 버튼만 두고, 온브랜딩
관리자 화면으로 가는 버튼/링크는 일부러 두지 않는다 - 마크로버 담당자가
어떤 경로로 접속하든(기본 주소든 /markrover든) 온브랜딩 화면으로 넘어갈
방법이 전혀 안 보이게 하기 위함이다. 온브랜딩 담당자는 이 화면을 거치지
않고 /onbranding_settings 주소로 직접 접속한다(폐쇄망 환경이라 별도
인증 체계는 두지 않음).
"""

import streamlit as st
from dotenv import load_dotenv

load_dotenv()

st.set_page_config(page_title="OnVision", page_icon="🛡️", layout="wide")

# 이 화면은 사이드바를 쓰지 않으므로, 자동 페이지 목록 + 사이드바 영역 자체를 숨김.
# 마크로버 버튼도 화면 중앙에 크게 보이도록 스타일을 키움.
st.markdown(
    """
    <style>
    [data-testid="stSidebar"] { display: none !important; }
    [data-testid="stHeaderActionElements"] { display: none !important; }
    div[data-testid="stButton"] > button {
        font-size: 1.4rem;
        padding: 1.2rem 0;
    }
    </style>
    """,
    unsafe_allow_html=True,
)

left_spacer, center, right_spacer = st.columns([1, 1.2, 1])

with center:
    st.write("")
    st.write("")
    st.write("")
    st.write("")
    st.write("")
    st.write("")
    st.write("")
    st.write("")

    st.markdown(
        "<h1 style='text-align:center; margin-bottom:4px;'>OnVision</h1>",
        unsafe_allow_html=True,
    )
    st.markdown(
        "<p style='text-align:center; color:gray; margin-bottom:32px;'>"
        "2026년 안전한 조선소 작업환경 구축사업 - 비전 AI 안전 모니터링</p>",
        unsafe_allow_html=True,
    )

    if st.button("마크로버 관리자용", use_container_width=True, type="primary"):
        st.switch_page("pages/1_markrover.py")
