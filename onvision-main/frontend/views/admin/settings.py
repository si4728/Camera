"""
설정 화면 (온브랜딩 관리자용).
- NVR·카메라 등록/채널 매핑: 실제 백엔드 API 연동, 인라인 수정 가능
- 감지기능 on/off: 실제 백엔드 API(app.api.events의 EventType on/off) 연동
- 랜덤 이벤트 발생: 실제 백엔드 API(app.api.events, POST /api/events/random) 연동.
  테스트를 위해 실제 카메라 감지 없이 랜덤 이벤트를 발생시킨다.

카메라의 "설비번호"(camera.eq_id)는 마크로버 이벤트 API의 EQ_ID로 그대로 전송되는
값이다. camera_id(자동 증가 PK)와 달리 DB를 다시 만들어도 바뀌지 않아야 하므로
등록/수정 시 사람이 직접 입력하며, 카메라 간 중복될 수 없다(백엔드에서 409).
"""

import os

import httpx
import streamlit as st

BACKEND_URL = os.environ.get("BACKEND_URL", "http://localhost:8000")

GENERAL_EVENT_TYPE_LABELS = {
    "VIRTUAL_FENCE": "가상펜스 침입",
    "FALL_DOWN": "전도(쓰러짐)",
    "PPE_HELMET_MISSING": "안전모 미착용",
    "PPE_BELT_MISSING": "안전벨트 미착용",
    "PPE_HOOK_MISSING": "안전고리 미체결",
    "PPE_SHOES_MISSING": "안전화 미착용",
    "COLLISION_RISK": "충돌위험",
    "DOOR_OPEN": "문 개폐 확인",
}
THERMAL_EVENT_TYPE_LABELS = {
    "HIGH_TEMP": "표면 이상고온",
}
EVENT_TYPE_LABELS_BY_CAMERA_TYPE = {
    "GENERAL": GENERAL_EVENT_TYPE_LABELS,
    "THERMAL": THERMAL_EVENT_TYPE_LABELS,
}

DEFAULT_RANDOM_EVENT_DURATION_SEC = 10
MAX_RANDOM_EVENT_DURATION_SEC = 600  # 10분 - 백엔드(RandomEventCreate.duration_sec)와 동일한 상한

#: 설비번호(eq_id) 입력란에 함께 보여주는 안내. 등록/수정 폼이 같은 문구를 쓴다.
_EQ_ID_HELP = (
    "마크로버에 이벤트를 보낼 때 EQ_ID로 그대로 전송됩니다. 마크로버가 부여한 값을 "
    "정확히 입력하세요(카메라마다 서로 달라야 합니다)."
)


def render():
    st.header("설정", anchor=False)

    if "nvr_form_version" not in st.session_state:
        st.session_state["nvr_form_version"] = 0
    if "camera_form_version" not in st.session_state:
        st.session_state["camera_form_version"] = 0
    if "nvr_editing_id" not in st.session_state:
        st.session_state["nvr_editing_id"] = None
    if "camera_editing_id" not in st.session_state:
        st.session_state["camera_editing_id"] = None

    tab_nvr_camera, tab_feature, tab_random_event = st.tabs(
        ["NVR·카메라 등록/채널 매핑", "감지기능 on/off", "테스트용 이벤트 발생"]
    )

    with tab_nvr_camera:
        _render_nvr_camera_tab()

    with tab_feature:
        _render_feature_toggle_tab()

    with tab_random_event:
        _render_random_event_tab()


def _render_nvr_camera_tab():
    st.subheader("1. NVR 등록", anchor=False)

    nvr_form_version = st.session_state["nvr_form_version"]

    with st.form(f"nvr_register_form_{nvr_form_version}"):
        nvr_name = st.text_input("NVR 이름 *", placeholder="예: 1공장 NVR")

        col1, col2 = st.columns(2)
        with col1:
            ip_address = st.text_input("IP 주소 *", placeholder="192.168.1.10")
        with col2:
            port = st.number_input("포트 *", min_value=1, max_value=65535, value=80)

        col3, col4 = st.columns(2)
        with col3:
            account_id = st.text_input("계정 ID *")
        with col4:
            account_password = st.text_input("비밀번호 *", type="password")

        st.caption("* 필수 입력")

        if st.form_submit_button("NVR 등록", type="primary"):
            if not all([nvr_name, ip_address, account_id, account_password]):
                st.error("필수값을 입력하세요.")
            else:
                api_base_url = f"http://{ip_address}:{int(port)}"
                try:
                    response = httpx.post(
                        f"{BACKEND_URL}/api/nvr",
                        json={
                            "nvr_name": nvr_name,
                            "ip_address": ip_address,
                            "port": int(port),
                            "account_id": account_id,
                            "account_password": account_password,
                            "api_base_url": api_base_url,
                        },
                        timeout=5,
                    )
                    response.raise_for_status()
                    st.success("NVR이 등록되었습니다.")
                    st.session_state["nvr_form_version"] += 1  # 폼 key를 바꿔 완전히 리셋
                    _fetch.clear()
                    st.rerun()
                except httpx.HTTPStatusError as e:
                    st.error(f"등록 실패: {e.response.json().get('message', e.response.text)}")
                except httpx.HTTPError as e:
                    st.error(f"등록 실패: {e}")

    nvr_list = _fetch(f"{BACKEND_URL}/api/nvr")
    if nvr_list:
        _render_nvr_table(nvr_list)
    else:
        st.caption("등록된 NVR이 없습니다.")

    st.divider()
    st.subheader("2. 카메라 등록 · 채널 매핑", anchor=False)

    if not nvr_list:
        st.info("먼저 NVR을 등록하세요.")
        return

    nvr_options = {n["nvr_name"]: n["nvr_id"] for n in nvr_list}
    camera_form_version = st.session_state["camera_form_version"]

    with st.form(f"camera_register_form_{camera_form_version}"):
        col_nvr, col_eq = st.columns(2)
        with col_nvr:
            selected_nvr_name = st.selectbox("소속 NVR *", list(nvr_options.keys()))
        with col_eq:
            eq_id = st.text_input(
                "설비번호 *",
                placeholder="예: CCNO-001(일반) / CCTM-001(열화상)",
                help=_EQ_ID_HELP,
            )

        col1, col2 = st.columns(2)
        with col1:
            camera_name = st.text_input("카메라 이름 *", placeholder="예: 3공장 정문")
            channel_no = st.number_input("NVR 채널 번호 *", min_value=1, value=1)
            screen_width = st.number_input("화면 가로(px) *", min_value=1, value=1920)
        with col2:
            install_location = st.text_input("설치 위치 설명", placeholder="예: 3공장 A동 정문")
            camera_type = st.selectbox("카메라 타입 *", ["GENERAL", "THERMAL"])
            screen_height = st.number_input("화면 세로(px) *", min_value=1, value=1080)

        st.caption("* 필수 입력")
        st.caption(f"설비번호: {_EQ_ID_HELP}")
        st.caption(
            "참고: 열화상 카메라(듀얼렌즈)는 일반 채널과 열화상 채널이 "
            "보통 연속된 두 채널로 분리되어 있습니다. 각각 별도의 카메라로 등록하세요."
        )

        if st.form_submit_button("카메라 등록", type="primary"):
            if not camera_name or not eq_id.strip():
                st.error("필수값을 입력하세요.")
            else:
                try:
                    response = httpx.post(
                        f"{BACKEND_URL}/api/cameras",
                        json={
                            "nvr_id": nvr_options[selected_nvr_name],
                            "channel_no": int(channel_no),
                            "camera_name": camera_name,
                            "camera_type": camera_type,
                            "eq_id": eq_id.strip(),
                            "install_location": install_location or None,
                            "screen_width": int(screen_width),
                            "screen_height": int(screen_height),
                        },
                        timeout=5,
                    )
                    response.raise_for_status()
                    st.success("카메라가 등록되었습니다.")
                    st.session_state["camera_form_version"] += 1  # 폼 key를 바꿔 완전히 리셋
                    _fetch.clear()
                    st.rerun()
                except httpx.HTTPStatusError as e:
                    st.error(f"등록 실패: {e.response.json().get('message', e.response.text)}")
                except httpx.HTTPError as e:
                    st.error(f"등록 실패: {e}")

    cameras = _fetch(f"{BACKEND_URL}/api/cameras")
    if cameras:
        nvr_name_by_id = {n["nvr_id"]: n["nvr_name"] for n in nvr_list}
        _render_camera_table(cameras, nvr_name_by_id, nvr_options)
    else:
        st.caption("등록된 카메라가 없습니다.")


def _render_nvr_table(nvr_list: list):
    st.caption("⚠️ 연결된 카메라가 있는 NVR은 삭제할 수 없습니다. 먼저 해당 카메라를 삭제해주세요.")

    editing_id = st.session_state["nvr_editing_id"]

    header = st.columns([1, 2, 2, 2, 1, 1])
    labels = ["ID", "이름", "IP 주소", "API Base URL", "", ""]
    for col, label in zip(header, labels, strict=True):
        if label:
            col.markdown(f"**{label}**")
        else:
            col.write("")
    st.markdown("<hr style='margin:2px 0 10px 0;'>", unsafe_allow_html=True)

    for n in nvr_list:
        if editing_id == n["nvr_id"]:
            _render_nvr_edit_row(n)
        else:
            with st.container(border=True):
                row = st.columns([1, 2, 2, 2, 1, 1])
                row[0].write(n["nvr_id"])
                row[1].write(n["nvr_name"])
                row[2].write(n["ip_address"])
                row[3].write(n["api_base_url"])
                if row[4].button("수정", key=f"nvr_edit_btn_{n['nvr_id']}"):
                    st.session_state["nvr_editing_id"] = n["nvr_id"]
                    st.rerun()
                if row[5].button("삭제", key=f"nvr_delete_btn_{n['nvr_id']}"):
                    if _delete_nvr(n["nvr_id"]):
                        st.success("NVR이 삭제되었습니다.")
                        _fetch.clear()
                        st.rerun()


def _render_nvr_edit_row(nvr: dict):
    with st.form(f"nvr_edit_form_{nvr['nvr_id']}"):
        nvr_name = st.text_input("NVR 이름 *", value=nvr["nvr_name"])

        col1, col2 = st.columns(2)
        with col1:
            ip_address = st.text_input("IP 주소 *", value=nvr["ip_address"])
        with col2:
            port = st.number_input("포트 *", min_value=1, max_value=65535, value=nvr["port"])

        col3, col4 = st.columns(2)
        with col3:
            account_id = st.text_input("계정 ID *", value=nvr.get("account_id", ""))
        with col4:
            account_password = st.text_input("비밀번호 (비워두면 기존 값 유지)", type="password")

        st.caption("* 필수 입력")

        col_save, col_cancel = st.columns(2)
        save = col_save.form_submit_button("저장", type="primary", use_container_width=True)
        cancel = col_cancel.form_submit_button("취소", use_container_width=True)

        if save:
            if not all([nvr_name, ip_address, account_id]):
                st.error("필수값을 입력하세요.")
            elif _update_nvr(
                nvr["nvr_id"],
                nvr_name,
                ip_address,
                f"http://{ip_address}:{int(port)}",
                int(port),
                account_id,
                account_password or None,
            ):
                st.session_state["nvr_editing_id"] = None
                _fetch.clear()
                st.rerun()
        if cancel:
            st.session_state["nvr_editing_id"] = None
            st.rerun()


def _render_camera_table(cameras: list, nvr_name_by_id: dict, nvr_options: dict):
    st.caption(
        "⚠️ 연결된 구역·이벤트·임계값이 있는 카메라는 삭제할 수 없습니다. "
        "먼저 관련 구역·설정을 정리해주세요."
    )

    editing_id = st.session_state["camera_editing_id"]

    header = st.columns([1, 2, 2, 2, 1, 1, 1, 1])
    labels = ["ID", "설비번호", "이름", "소속 NVR", "채널", "타입", "", ""]
    for col, label in zip(header, labels, strict=True):
        if label:
            col.markdown(f"**{label}**")
        else:
            col.write("")
    st.markdown("<hr style='margin:2px 0 10px 0;'>", unsafe_allow_html=True)

    for c in cameras:
        if editing_id == c["camera_id"]:
            _render_camera_edit_row(c, nvr_options)
        else:
            with st.container(border=True):
                row = st.columns([1, 2, 2, 2, 1, 1, 1, 1])
                row[0].write(c["camera_id"])
                row[1].write(c.get("eq_id") or "-")
                row[2].write(c["camera_name"])
                row[3].write(nvr_name_by_id.get(c["nvr_id"], "-"))
                row[4].write(c["channel_no"])
                row[5].write(c["camera_type"])
                if row[6].button("수정", key=f"camera_edit_btn_{c['camera_id']}"):
                    st.session_state["camera_editing_id"] = c["camera_id"]
                    st.rerun()
                if row[7].button("삭제", key=f"camera_delete_btn_{c['camera_id']}"):
                    if _delete_camera(c["camera_id"]):
                        st.success("카메라가 삭제되었습니다.")
                        _fetch.clear()
                        st.rerun()


def _render_camera_edit_row(camera: dict, nvr_options: dict):
    with st.form(f"camera_edit_form_{camera['camera_id']}"):
        nvr_names = list(nvr_options.keys())
        current_nvr_name = next(
            (name for name, nid in nvr_options.items() if nid == camera["nvr_id"]),
            nvr_names[0],
        )

        col_nvr, col_eq = st.columns(2)
        with col_nvr:
            selected_nvr_name = st.selectbox(
                "소속 NVR *", nvr_names, index=nvr_names.index(current_nvr_name)
            )
        with col_eq:
            eq_id = st.text_input("설비번호 *", value=camera.get("eq_id") or "", help=_EQ_ID_HELP)

        col1, col2 = st.columns(2)
        with col1:
            camera_name = st.text_input("카메라 이름 *", value=camera["camera_name"])
            channel_no = st.number_input("NVR 채널 번호 *", min_value=1, value=camera["channel_no"])
            screen_width = st.number_input(
                "화면 가로(px) *", min_value=1, value=camera["screen_width"]
            )
        with col2:
            install_location = st.text_input(
                "설치 위치 설명", value=camera.get("install_location") or ""
            )
            camera_type = st.selectbox(
                "카메라 타입 *",
                ["GENERAL", "THERMAL"],
                index=["GENERAL", "THERMAL"].index(camera["camera_type"]),
            )
            screen_height = st.number_input(
                "화면 세로(px) *", min_value=1, value=camera["screen_height"]
            )

        st.caption("* 필수 입력")
        st.caption(f"설비번호: {_EQ_ID_HELP}")

        col_save, col_cancel = st.columns(2)
        save = col_save.form_submit_button("저장", type="primary", use_container_width=True)
        cancel = col_cancel.form_submit_button("취소", use_container_width=True)

        if save:
            if not camera_name or not eq_id.strip():
                st.error("필수값을 입력하세요.")
            elif _update_camera(
                camera["camera_id"],
                camera_name,
                int(channel_no),
                camera_type,
                install_location or None,
                int(screen_width),
                int(screen_height),
                nvr_options[selected_nvr_name],
                eq_id.strip(),
            ):
                st.session_state["camera_editing_id"] = None
                _fetch.clear()
                st.rerun()
        if cancel:
            st.session_state["camera_editing_id"] = None
            st.rerun()


def _update_nvr(
    nvr_id: int,
    nvr_name: str,
    ip_address: str,
    api_base_url: str,
    port: int,
    account_id: str,
    account_password: str | None,
) -> bool:
    payload = {
        "nvr_name": nvr_name,
        "ip_address": ip_address,
        "api_base_url": api_base_url,
        "port": port,
        "account_id": account_id,
    }
    if account_password:  # 비워두면 기존 비밀번호를 그대로 유지(요청에 아예 안 넣음)
        payload["account_password"] = account_password

    try:
        response = httpx.patch(
            f"{BACKEND_URL}/api/nvr/{nvr_id}",
            json=payload,
            timeout=5,
        )
        response.raise_for_status()
        st.success("NVR이 수정되었습니다.")
        return True
    except httpx.HTTPStatusError as e:
        st.error(f"수정 실패: {e.response.json().get('message', e.response.text)}")
        return False
    except httpx.HTTPError as e:
        st.error(f"수정 실패: {e}")
        return False


def _update_camera(
    camera_id: int,
    camera_name: str,
    channel_no: int,
    camera_type: str,
    install_location: str | None,
    screen_width: int,
    screen_height: int,
    nvr_id: int,
    eq_id: str,
) -> bool:
    try:
        response = httpx.patch(
            f"{BACKEND_URL}/api/cameras/{camera_id}",
            json={
                "camera_name": camera_name,
                "channel_no": channel_no,
                "camera_type": camera_type,
                "install_location": install_location,
                "screen_width": screen_width,
                "screen_height": screen_height,
                "nvr_id": nvr_id,
                "eq_id": eq_id,
            },
            timeout=5,
        )
        response.raise_for_status()
        st.success("카메라가 수정되었습니다.")
        return True
    except httpx.HTTPStatusError as e:
        st.error(f"수정 실패: {e.response.json().get('message', e.response.text)}")
        return False
    except httpx.HTTPError as e:
        st.error(f"수정 실패: {e}")
        return False


def _delete_nvr(nvr_id: int) -> bool:
    try:
        response = httpx.delete(f"{BACKEND_URL}/api/nvr/{nvr_id}", timeout=5)
        response.raise_for_status()
        return True
    except httpx.HTTPStatusError as e:
        st.error(f"삭제 실패: {e.response.json().get('message', e.response.text)}")
        return False
    except httpx.HTTPError as e:
        st.error(f"삭제 실패: {e}")
        return False


def _delete_camera(camera_id: int) -> bool:
    try:
        response = httpx.delete(f"{BACKEND_URL}/api/cameras/{camera_id}", timeout=5)
        response.raise_for_status()
        return True
    except httpx.HTTPStatusError as e:
        st.error(f"삭제 실패: {e.response.json().get('message', e.response.text)}")
        return False
    except httpx.HTTPError as e:
        st.error(f"삭제 실패: {e}")
        return False


def _render_feature_toggle_tab():
    st.subheader("감지기능 on/off", anchor=False)
    st.caption(
        "카메라나 구역 단위가 아니라, 시스템 전체에서 이 기능을 쓸지 말지를 켜고 끕니다. "
        "평소에는 꺼두고, 현장 점검·검증 시에만 켭니다."
    )
    st.warning(
        "⚠️ 여기서 켜고 끈 내용은 화면에는 바로 반영되지만, 실제 감지 동작에는 "
        "즉시 반영되지 않습니다. 백엔드 서버를 재시작해야 실제로 적용됩니다."
    )

    event_types = _fetch(f"{BACKEND_URL}/api/events/types")
    if not event_types:
        st.caption("등록된 이벤트 유형이 없습니다.")
        return

    for et in event_types:
        is_active = st.toggle(
            et["event_type_name"],
            value=et["is_active"],
            key=f"event_type_{et['event_type_code']}",
        )
        if is_active != et["is_active"]:
            if _update_event_type(et["event_type_code"], is_active):
                _fetch.clear()
                st.rerun()


def _update_event_type(event_type_code: str, is_active: bool) -> bool:
    try:
        response = httpx.patch(
            f"{BACKEND_URL}/api/events/types/{event_type_code}",
            json={"is_active": is_active},
            timeout=5,
        )
        response.raise_for_status()
        return True
    except httpx.HTTPStatusError as e:
        st.error(
            f"'{event_type_code}' 수정 실패: {e.response.json().get('message', e.response.text)}"
        )
        return False
    except httpx.HTTPError as e:
        st.error(f"'{event_type_code}' 수정 실패: {e}")
        return False


def _render_random_event_tab():
    st.subheader("랜덤 이벤트 발생", anchor=False)
    st.caption(
        "실제 카메라 감지 없이 랜덤 이벤트를 발생시킵니다. "
        "발생 위치와 온도(이상고온)는 서버가 매번 무작위로 생성합니다."
    )

    nvr_list = _fetch(f"{BACKEND_URL}/api/nvr")
    if not nvr_list:
        st.info("먼저 '1. NVR 등록' 탭에서 NVR과 카메라를 등록하세요.")
        return

    nvr_options = {n["nvr_name"]: n["nvr_id"] for n in nvr_list}
    selected_nvr_name = st.selectbox("NVR", list(nvr_options.keys()), key="random_event_nvr")
    selected_nvr_id = nvr_options[selected_nvr_name]

    cameras = _fetch(f"{BACKEND_URL}/api/cameras?nvr_id={selected_nvr_id}")
    if not cameras:
        st.info("이 NVR에 등록된 카메라가 없습니다. 먼저 카메라를 등록하세요.")
        return

    # 어느 설비로 이벤트가 나가는지 헷갈리지 않도록 설비번호(eq_id)도 함께 표시한다.
    camera_options = {
        f"{c['camera_name']} [{c.get('eq_id') or '-'}] (CH{c['channel_no']}, {c['camera_type']})": c
        for c in cameras
    }
    selected_camera_label = st.selectbox(
        "카메라", list(camera_options.keys()), key="random_event_camera"
    )
    selected_camera = camera_options[selected_camera_label]
    camera_type = selected_camera["camera_type"]

    event_type_labels = EVENT_TYPE_LABELS_BY_CAMERA_TYPE[camera_type]
    event_type_options = {label: code for code, label in event_type_labels.items()}
    selected_event_type_label = st.selectbox(
        "발생시킬 이벤트 종류",
        list(event_type_options.keys()),
        key="random_event_type",
        help="카메라 타입(GENERAL/THERMAL)에 따라 선택 가능한 이벤트 종류가 제한됩니다.",
    )
    selected_event_type_code = event_type_options[selected_event_type_label]

    duration_sec = st.number_input(
        "이벤트 지속 시간(초)",
        min_value=1,
        max_value=MAX_RANDOM_EVENT_DURATION_SEC,
        value=DEFAULT_RANDOM_EVENT_DURATION_SEC,
        step=1,
        key="random_event_duration",
        help=f"최대 {MAX_RANDOM_EVENT_DURATION_SEC}초(10분)까지 지정할 수 있습니다.",
    )

    if st.button("이벤트 발생", type="primary", key="random_event_submit"):
        try:
            response = httpx.post(
                f"{BACKEND_URL}/api/events/random",
                json={
                    "camera_id": selected_camera["camera_id"],
                    "event_type_code": selected_event_type_code,
                    "duration_sec": int(duration_sec),
                },
                timeout=5,
            )
            response.raise_for_status()
            result = response.json()
            zone_note = (
                f", zone_id={result['zone_id']}" if result.get("zone_id") is not None else ""
            )
            st.success(
                f"랜덤 이벤트 발생을 시작했습니다(camera_id={result['camera_id']}"
                f"{zone_note}, {duration_sec}초간 진행). 잠시 후 확인할 수 있습니다."
            )
        except httpx.HTTPStatusError as e:
            st.error(f"발생 실패: {e.response.json().get('message', e.response.text)}")
        except httpx.HTTPError as e:
            st.error(f"발생 실패: {e}")


@st.cache_data(ttl=5)
def _fetch(url: str) -> list:
    try:
        response = httpx.get(url, timeout=5)
        response.raise_for_status()
        return response.json()
    except httpx.HTTPError:
        return []
