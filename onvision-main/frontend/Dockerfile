FROM python:3.11-slim

RUN pip install --no-cache-dir uv==0.8.17

WORKDIR /app

COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev

# app.py(첫 화면)뿐 아니라 pages/(마크로버·온브랜딩 페이지), views/(각 화면
# 실제 로직), components/(카메라 미리보기 등 공용 컴포넌트)도 컨테이너에
# 포함해야 함 - 이 중 하나라도 빠지면 st.switch_page()나 각 화면의 import가
# 실패한다.
COPY app.py ./
COPY pages ./pages
COPY views ./views
COPY components ./components

ENV PATH="/app/.venv/bin:${PATH}"

EXPOSE 8501

CMD ["uv", "run", "--no-dev", "streamlit", "run", "app.py", "--server.address", "0.0.0.0", "--server.port", "8501"]
