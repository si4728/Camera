"""Dashboard controls for on-demand video discovery."""
PANEL_HTML = """
<section class="discovery-panel training-panel" aria-label="영상 서비스 탐색">
<header><div><p>VIDEO DISCOVERY</p><h2>네트워크 영상 서비스 탐색</h2></div><span class="discovery-state">대기</span></header>
<div class="discovery-controls"><label for="discovery-networks">탐색할 IPv4 대역 (쉼표로 구분)</label>
<input id="discovery-networks" placeholder="자동 감지 중…" aria-describedby="discovery-help">
<button class="discovery-start" type="button" disabled>네트워크 + 설정 주소 탐색</button>
<button class="discovery-config" type="button">설정 주소만 검사</button></div>
<p id="discovery-help" class="training-help">현재 PC의 로컬 대역과 config 주소를 검사합니다. 자동 감지는 인터페이스별 최대 /24, 전체 최대 512개 주소입니다. 포트: 80, 443, 554, 8554, 8080, 8000, 84, 8899. 다른 대역은 직접 입력하세요. 설정 장치의 주요 포트도 검사하며, 응답한 HTTP 서비스는 대표 MJPEG 경로 3개를 추가 확인합니다.</p>
<p class="training-help">프로토콜 응답과 실제 영상 형식 확인을 구분합니다. 인증이 필요한 장치와 영상 경로 미확인 서비스도 표시합니다. 카메라 등록은 자동 변경하지 않습니다.</p>
<div class="discovery-scroll"><table class="discovery-table"><thead><tr><th>출처</th><th>주소</th><th>프로토콜 / 형식</th><th>입력 지원</th><th>확인 결과</th></tr></thead><tbody class="discovery-results"><tr><td colspan="5">아직 탐색하지 않았습니다.</td></tr></tbody></table></div>
</section>
"""
CSS = """
.discovery-controls{display:flex;flex-wrap:wrap;align-items:center;gap:10px;margin-top:14px}.discovery-controls input{flex:1;min-width:220px}.discovery-controls input,.discovery-controls button{background:#13263c;color:#dce9f7;border:1px solid #385574;padding:10px;border-radius:8px}.discovery-controls button{cursor:pointer}.discovery-controls button:disabled{opacity:.5;cursor:wait}.discovery-scroll{overflow:auto;margin-top:14px}.discovery-table{width:100%;border-collapse:collapse;text-align:left;font-size:12px}.discovery-table th,.discovery-table td{padding:10px;border-bottom:1px solid #28415f;overflow-wrap:anywhere}.discovery-table th{color:#91a4bb}.discovery-table td:nth-child(2){min-width:220px}
"""
JS = """
(() => {
  const panel=document.querySelector('.discovery-panel'); if(!panel)return;
  const input=panel.querySelector('input'),start=panel.querySelector('.discovery-start'),config=panel.querySelector('.discovery-config'),state=panel.querySelector('.discovery-state'),body=panel.querySelector('tbody');
  let timer=null, running=false;
  const labels={media_confirmed:'영상 형식 확인',protocol_confirmed:'프로토콜 응답 확인',auth_required:'인증 필요',unreachable:'응답 없음',unsupported:'지원하지 않음'};
  const render=data=>{
    running=!!data.running; start.disabled=config.disabled=running;
    state.textContent=data.error||`${data.running?'탐색 중':'완료'} ${data.completed}/${data.total} · ${data.results.length}건`;
    body.replaceChildren();
    for(const row of data.results){
      const tr=document.createElement('tr');
      const support=row.supported?(row.protocol==='RTSP'?'지원 (경로 확인 필요)':'지원 형식'):(row.media==='hls'?'미지원 (HLS)':row.status==='auth_required'?'인증 후 확인':'미확인');
      for(const text of [row.source!=='network'?`설정: ${row.camera_id}`:'네트워크',row.url,`${row.protocol} / ${row.media==='unknown'?'형식 미확인':row.media.toUpperCase()}`,support,`${labels[row.status]||row.status} · ${row.detail}`]){const td=document.createElement('td');td.textContent=text;tr.append(td)}
      body.append(tr);
    }
    if(!data.results.length){const tr=document.createElement('tr'),td=document.createElement('td');td.colSpan=5;td.textContent=data.running?'응답을 확인하고 있습니다.':'발견된 서비스가 없습니다.';tr.append(td);body.append(tr)}
  };
  const poll=async()=>{try{const response=await fetch('/api/v1/discovery',{cache:'no-store'});if(!response.ok)throw new Error('결과 조회 실패');const data=await response.json();render(data);if(data.running)timer=setTimeout(poll,1000)}catch(error){state.textContent=error.message;start.disabled=config.disabled=false}};
  const run=async networks=>{clearTimeout(timer);start.disabled=config.disabled=true;try{const response=await fetch('/api/v1/discovery',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({networks})});const data=await response.json();if(!response.ok)throw new Error(data.error||'탐색 시작 실패');render(data);if(data.running)timer=setTimeout(poll,500)}catch(error){state.textContent=error.message;if(error.message.includes('이미 탐색'))poll();else start.disabled=config.disabled=false}};
  start.addEventListener('click',()=>{const networks=input.value.split(',').map(s=>s.trim()).filter(Boolean);if(!networks.length){state.textContent='대역을 입력하거나 설정 주소만 검사를 선택하세요.';return}run(networks)});
  config.addEventListener('click',()=>run([]));
  fetch('/api/v1/discovery/networks',{cache:'no-store'}).then(r=>{if(!r.ok)throw new Error();return r.json()}).then(data=>{input.value=data.networks.join(', ');input.placeholder='예: 192.168.0.0/24';start.disabled=running}).catch(()=>{input.placeholder='예: 192.168.0.0/24';start.disabled=running;state.textContent='대역을 직접 입력하세요.'});
  poll();
})();
"""
