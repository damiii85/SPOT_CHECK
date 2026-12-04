import {api} from "./api.js";
import {createMap, pinLabel} from "./map.js";

const byId = id => document.getElementById(id);
let result = null;
let mapConfigLoading = null;
const renderedMaps = new Set();
let busy = false;
let visitTarget = null;
let reportVersion = 0;
let reportOffset = 0;
let listingEditors = [];
const visitLabels = {scheduled: "예정", in_progress: "진행 중", completed: "완료"};
const photoLimitBytes = 2 * 1024 * 1024;
const reportPhotoLimitBytes = 8 * 1024 * 1024;
const reportPageSize = 20;
const number = new Intl.NumberFormat("ko-KR", {maximumFractionDigits: 2});
const seoulDate = new Intl.DateTimeFormat("sv-SE", {timeZone: "Asia/Seoul"});
const statusLabels = {met: "조건 충족", not_met: "조건 미충족", needs_verification: "확인 필요"};
const stages = {analyze: "요청 분석", resolve: "지역·업종 확인", execute: "후보 분석"};
const tools = {search_candidates: "상권 후보 조회", search_nearby: "역·시설 검색", get_market_stats: "부동산 통계 조회", count_bus_stops: "버스정류장 조회"};
const warningMessages = {
    MISSING_API_KEY: "API 키 설정이 필요해 일부 데이터를 조회하지 못했어요.",
    UPSTREAM_ERROR: "외부 데이터 제공처에서 정상 응답을 받지 못했어요.",
    TIMEOUT: "외부 데이터 조회 시간이 초과됐어요.",
    RATE_LIMITED: "외부 데이터 제공처의 호출 한도에 도달했어요.",
    LOG_STORAGE_UNAVAILABLE: "실행 로그를 저장하지 못했어요.",
};
const constraintLabels = {station_distance_m: "역 거리", monthly_rent_krw: "월세 예산"};

function node(tag, text, className) {
    const element = document.createElement(tag);
    if (text !== undefined) element.textContent = text;
    if (className) element.className = className;
    return element;
}

function button(label, action, className = "secondary") {
    const element = node("button", label, className);
    element.type = "button";
    element.addEventListener("click", action);
    return element;
}

function facts(target, rows) {
    target.replaceChildren(...rows.map(([label, value]) => {
        const row = node("div");
        row.append(node("dt", label), typeof value === "string" ? node("dd", value) : value);
        return row;
    }));
}

function badge(status, label = statusLabels[status] || "확인 필요") {
    const element = node("span", label, "badge");
    element.dataset.status = status;
    return element;
}

function candidateStatus(item) {
    const unverified = Object.entries(item.checks).filter(([, check]) => check.status === "needs_verification");
    if (item.outcome === "needs_verification" && unverified.length === 1 && unverified[0][0] === "monthly_rent_krw") {
        return "매물 월세 미확인";
    }
    return statusLabels[item.outcome] || "확인 필요";
}

function rentReference(item, budget) {
    const stat = item.evidence?.market_stats?.data?.metrics?.find(metric => metric.metric === "rent");
    if (!budget || !Number.isFinite(stat?.value) || stat.value <= 0 || !["천원/㎡", "천원/m²"].includes(stat.unit)) {
        return null;
    }
    return {stat, area: budget / (stat.value * 1000)};
}

function addMessage(role, text) {
    byId("chat-welcome").hidden = true;
    byId("reset-button").hidden = false;
    const message = node("article", undefined, "chat-message " + role);
    const body = node("div", undefined, "bubble");
    const bubble = node("p", text, "bubble-text");
    body.append(bubble);
    message.append(node("p", role === "user" ? "나" : "SPOT CHECK", "chat-author"), body);
    byId("conversation").append(message);
    requestAnimationFrame(() => message.scrollIntoView({block: "nearest"}));
    return {body, bubble};
}

function renderInlineAnalysis(response, body) {
    const panel = byId("analysis-result-template").content.firstElementChild.cloneNode(true);
    const part = name => panel.querySelector('[data-part="' + name + '"]');
    const candidates = response.candidates;
    let selectedId = candidates[0]?.candidate_id ?? null;
    let expandedId = selectedId;
    let map = null;
    let mapRequested = false;
    const highlights = part("highlights");
    highlights.hidden = candidates.length === 0;
    highlights.replaceChildren(...candidates.slice(0, 3).map(item => {
        const line = node("li");
        line.append(node("strong", item.name));
        line.append(document.createTextNode(
            " · 동종 점포 " + number.format(item.competitor_count) + "곳 · " + candidateStatus(item),
        ));
        return line;
    }));
    body.append(panel);
    const budget = response.conditions?.max_monthly_rent_krw;
    const reference = candidates.map(item => rentReference(item, budget)).find(Boolean);
    if (reference) {
        const region = reference.stat.region_name || "지역";
        const summary = node("p", `${region} 시도 통계 기준, 월 ${number.format(budget)}원은 임대면적 약 ${number.format(reference.area)}㎡에 해당합니다.`, "subtle");
        highlights.after(summary);
    }
    renderSummary(response, part);
    const warnings = part("warnings");
    warnings.replaceChildren(...response.warnings.map(code => node("li", warningMessages[code] || code)));
    warnings.hidden = !warnings.children.length;

    function drawCandidates() {
        const list = part("candidates");
        const selected = candidates.find(item => item.candidate_id === selectedId);
        part("candidate-actions").hidden = !selected;
        part("candidate-selection").textContent = selected ? selected.name : "";
        part("save-report").onclick = selected ? () => openVisit(selected, null, response.run_id) : null;
        list.replaceChildren(...candidates.map((item, index) => {
            const active = item.candidate_id === selectedId;
            const expanded = item.candidate_id === expandedId;
            const card = node("article", undefined, active ? "candidate active" : "candidate");
            const toggle = button("", () => selectCandidate(item.candidate_id, false, true), "candidate-toggle");
            toggle.setAttribute("aria-expanded", String(expanded));
            toggle.append(node("span", pinLabel(index), "pin-label"), node("strong", item.name), badge(item.outcome, candidateStatus(item)));
            card.append(toggle);
            if (expanded) addCandidateDetail(card, item, response);
            return card;
        }));
    }

    function selectCandidate(id, scroll = false, toggle = false) {
        expandedId = toggle && id === expandedId ? null : id;
        selectedId = id;
        drawCandidates();
        map?.select(candidates.find(item => item.candidate_id === selectedId), response.conditions?.max_station_distance_m);
        if (scroll) panel.querySelector(".candidate.active")?.scrollIntoView({block: "nearest", behavior: "smooth"});
        if (toggle) {
            const matchingIndex = candidates.findIndex(item => item.candidate_id === id);
            part("candidates").children[matchingIndex]?.querySelector("button")?.focus();
        }
    }

    drawCandidates();
    part("candidate-title").textContent = "창업 후보 상권 " + candidates.length + "곳";
    part("empty-candidates").hidden = candidates.length > 0;
    part("map-panel").hidden = !candidates.length;
    if (!candidates.length) return;
    const more = part("more");
    more.addEventListener("toggle", async () => {
        if (!more.open) return;
        if (map) {
            map.resize();
            return;
        }
        if (mapRequested) return;
        mapRequested = true;
        try {
            mapConfigLoading ??= api.mapConfig().catch(error => {
                mapConfigLoading = null;
                throw error;
            });
            const config = await mapConfigLoading;
            if (!config.kakao_map_js_key) throw new Error("카카오 지도 JavaScript 키를 설정하면 지도가 표시됩니다.");
            if (!panel.isConnected || !more.open) return;
            const instance = await createMap(part("map"), config.kakao_map_js_key, selectCandidate);
            if (!panel.isConnected) return;
            map = instance;
            renderedMaps.add(map);
            part("map-note").hidden = true;
            map.render(candidates, candidates.find(item => item.candidate_id === selectedId), response.conditions?.max_station_distance_m);
        } catch (error) {
            part("map-note").textContent = error.message;
        } finally {
            mapRequested = false;
        }
    });
}

function renderSummary(response, part) {
    const conditions = response.conditions;
    part("conditions-panel").hidden = !conditions;
    if (conditions) facts(part("conditions"), [
        ["업종", conditions.industry || "미지정"], ["지역", conditions.region || "미지정"],
        ...(conditions.landmark ? [["기준 장소", conditions.landmark + " · " + (conditions.max_landmark_distance_m ?? 1000) + "m"]] : []),
        ["월 임대 예산", conditions.max_monthly_rent_krw ? number.format(conditions.max_monthly_rent_krw) + "원" : "미지정"],
        ["역 거리 기준", conditions.max_station_distance_m ? number.format(conditions.max_station_distance_m) + "m 이내" : "미지정"],
        ...(conditions.reference_date ? [["요청 기준일", conditions.reference_date]] : []),
        ...(conditions.visit_date ? [["희망 답사일", conditions.visit_date]] : []),
    ]);
    const events = response.events.flatMap(event => {
        const p = event.payload;
        if (event.type === "stage_started") return [stages[p.stage] || p.stage];
        if (event.type === "plan_created") return ["조회 계획 · " + Object.keys(p.steps).map(id => tools[id] || id).join(" → ")];
        if (event.type === "tool_finished") return [(tools[p.tool] || p.tool) + (p.ok ? " 완료" : " 실패 · " + p.code) + " · " + p.duration_ms + "ms"];
        if (event.type === "tool_reused") return [(tools[p.tool] || p.tool) + " 결과 재사용"];
        if (event.type === "replan") return ["대체 지역 탐색 " + p.round + "회 · " + p.region_code];
        return [];
    });
    part("events").replaceChildren(...(events.length ? events : ["분석을 시작하면 실행 과정이 표시됩니다."]).map(text => node("li", text)));
}

function marketEvidence(item) {
    const evidence = item.evidence?.historical_market;
    const details = node("details", undefined, "historical-evidence");
    details.append(node("summary", "상권 근거 보기"));
    if (evidence?.status !== "available") {
        details.append(node("p", evidence?.status === "outside_coverage"
            ? "현재 자료 범위는 대구 수성못·수성못역 후보입니다."
            : "이 후보에 저장된 과거 상권 자료가 없습니다.", "subtle"));
        return details;
    }
    if (evidence.pdf) {
        const pdf = evidence.pdf;
        details.append(
            node("h4", "PDF 상권 분석"),
            node("p", pdf.scope + " · 자료 기준 " + pdf.period, "subtle"),
            node("blockquote", pdf.excerpt, "market-excerpt"),
            node("small", pdf.file + " · " + pdf.page + "쪽", "subtle"),
        );
    }
    if (evidence.stores) {
        const stores = evidence.stores;
        const source = node("a", "소상공인시장진흥공단 상가정보 API");
        source.href = "https://www.data.go.kr/data/15012005/openapi.do";
        source.target = "_blank";
        source.rel = "noopener noreferrer";
        details.append(
            node("h4", "수집된 상가 CSV"),
            node("p", "파일럿 중심점(" + stores.center_lat + ", " + stores.center_lon +
                ") 반경 " + number.format(stores.radius_m) + "m · 전체 업종 " +
                number.format(stores.count) + "곳 · 수집일 " + seoulDate.format(new Date(stores.collected_at_utc))),
            node("p", "CSV 수집 반경, PDF 상권 경계, 후보의 동종 점포 집계 범위는 서로 다릅니다.", "subtle"),
            source,
        );
    }
    return details;
}

function addCandidateDetail(card, item, response) {
    const detail = node("div", undefined, "detail");
    const overview = node("dl", undefined, "facts");
    const access = item.evidence?.accessibility;
    const station = access?.nearest_station ?? item.evidence?.nearby_stations?.data?.places?.[0];
    const distance = access?.nearest_station?.distance_m ?? item.checks.station_distance_m?.actual ?? station?.distance_m;
    const stationArea = item.count_scope === "station_radius_in_searched_region";
    const landmarkArea = item.count_scope === "landmark_radius_in_searched_region";
    const rows = [[stationArea || landmarkArea ? "반경 내 동종 점포 수" : "경쟁 점포 수", number.format(item.competitor_count) + "곳"],
        ["가까운 역", station?.name || "확인된 역 없음"],
        ["가까운 역까지 직선거리", distance == null ? "자료 없음" : "약 " + number.format(Math.round(distance)) + "m"]];
    if (access) {
        const radius = number.format(access.radius_m) + "m";
        const stations = access.station_count == null ? "확인 불가" :
            number.format(access.station_count) + "개" + (access.station_has_more ? " 이상" : "") +
            (access.station_names.length ? " · " + access.station_names.join(", ") : "");
        rows.push(["지하철역 (반경 " + radius + ")", stations],
            ["버스정류장 (반경 " + radius + ")", access.bus_stop_count == null ?
                "확인 불가" : number.format(access.bus_stop_count) + "개"]);
    }
    if (stationArea || landmarkArea) {
        rows.push(["추천 탐색 범위", item.name + " 기준 " + item.search_radius_m + "m 이내"]);
    }
    facts(overview, rows);
    if (stationArea || landmarkArea) detail.append(node("p", "핀은 탐색 기준점입니다. 표시된 반경에서 임대 매물을 찾아보세요.", "subtle"));
    detail.append(overview);
    if (item.failed_constraints?.length) {
        const labels = item.failed_constraints.map(id => constraintLabels[id] || id);
        detail.append(node("p", "추천 제외 · " + labels.join(", ") + " 조건 미충족", "subtle"));
    }
    const checks = Object.entries(item.checks).filter(([key, check]) =>
        key !== "monthly_rent_krw" || check.status !== "needs_verification"
    );
    if (checks.length) {
        const section = node("section");
        section.append(node("h3", "조건별 판정"));
        const list = node("dl", undefined, "facts");
        facts(list, checks.map(([key, check]) => {
            const cell = node("dd");
            cell.append(badge(check.status, check.status === "met" ? "충족" : check.status === "not_met" ? "미충족" : "확인 필요"));
            const unit = key === "station_distance_m" ? "m" : "원";
            return [(key === "station_distance_m" ? "역 거리 ≤ " : "월세 ≤ ") + number.format(check.limit) + unit, cell];
        }));
        section.append(list);
        detail.append(section);
    }
    const market = node("section");
    market.append(node("h3", "지역 부동산 통계 · 참고"));
    const stats = item.evidence?.market_stats?.data?.metrics ?? [];
    if (stats.length) {
        const list = node("dl", undefined, "facts");
        facts(list, stats.map(stat => [
            stat.metric === "rent" ? "소규모 상가 임대료" : "공실률",
            stat.value == null ? "자료 없음" : number.format(stat.value) + " " + (stat.unit || ""),
        ]));
        market.append(list);
        const period = stats.find(stat => stat.region_name);
        if (period) market.append(node("small", period.region_name + " 시도 통계 · " + (period.period_label || period.period), "subtle"));
    } else market.append(node("p", "조회 가능한 지역 통계가 없습니다.", "subtle"));
    const landPrice = item.evidence?.market_stats?.data?.land_price_change;
    if (landPrice?.value != null) {
        market.append(node("p", "전국 지가변동률 · " + (landPrice.period_label || landPrice.period) +
            " · " + number.format(landPrice.value) + " " + (landPrice.unit || "%"), "subtle"));
    }
    const budget = response.conditions?.max_monthly_rent_krw;
    const reference = rentReference(item, budget);
    if (reference) {
        const estimate = node("dl", undefined, "facts");
        facts(estimate, [
            ["입력 예산 · 월 " + number.format(budget) + "원", "통계상 약 " + number.format(reference.area) + "㎡"],
        ]);
        market.append(estimate, node("small", "보증금을 월세로 환산한 시도 평균으로 계산한 참고 면적입니다. 개별 매물의 월세와 면적은 다를 수 있습니다.", "subtle"));
    } else if (budget) {
        market.append(node("p", "비교할 수 있는 임대료 통계가 없어 예산에 해당하는 면적을 계산할 수 없습니다.", "subtle"));
    }
    detail.append(market);
    detail.append(marketEvidence(item));

    const listings = node("section");
    listings.append(node("h3", "임대 매물 검색"));
    const search = new URL("https://new.land.naver.com/offices");
    search.search = new URLSearchParams({ms: [item.lat, item.lng, 17].join(","), a: "SG", b: "B2", e: "RETAIL"});
    const link = node("a", "네이버 부동산에서 상가 월세 보기 ↗", "secondary listing-link");
    link.href = search.href;
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    const fallback = node("a", "네이버 부동산 홈 ↗");
    fallback.href = "https://land.naver.com/";
    fallback.target = "_blank";
    fallback.rel = "noopener noreferrer";
    listings.append(link, node("small", "매물의 실제 거리와 월세는 부동산 화면에서 확인하세요. ", "subtle"), fallback);
    detail.append(listings);

    const sources = node("section");
    const sourceNames = ["소상공인시장진흥공단", "한국부동산원", "카카오"];
    if (access?.bus_stop_count != null) sourceNames.push("국토교통부 TAGO");
    sources.append(node("h3", "데이터 출처"), node("small", sourceNames.join(" · "), "subtle"));
    detail.append(sources);
    card.append(detail);
}

async function analyze(message, sample = false) {
    if (busy || !message) return;
    busy = true;
    byId("analyze-button").disabled = true;
    byId("reset-button").disabled = true;

    addMessage("user", message);
    const turn = addMessage("assistant", "");
    const loading = byId("analysis-loading-template").content.firstElementChild.cloneNode(true);
    turn.bubble.hidden = true;
    turn.body.append(loading);
    try {
        const signal = AbortSignal.timeout(60000);
        const response = sample
            ? await api.sample(signal)
            : await api.chat({message, session_id: result?.session_id}, signal);
        if (response.warnings.includes("REQUEST_ANALYSIS_UNAVAILABLE")) {
            turn.bubble.textContent = response.message;
            return;
        }
        if (!sample) {
            result = response;
            byId("message").placeholder = "예: 역 거리만 300m로 바꿔줘";
        }
        turn.bubble.textContent = response.message;
        if (response.candidates.length || response.conditions) {
            renderInlineAnalysis(response, turn.body);
        }
    } catch (error) {
        turn.bubble.textContent = error.name === "TimeoutError"
            ? "조회가 오래 걸려 중단했어요. 같은 조건으로 다시 시도해 주세요."
            : error.message;
    } finally {
        loading.remove();
        turn.bubble.hidden = false;
        busy = false;
        byId("analyze-button").disabled = false;
        byId("reset-button").disabled = false;

    }
}

function renderListingPhotos(target, photos, removePhoto) {
    target.replaceChildren(...photos.map((source, index) => {
        const preview = node("figure");
        const image = node("img");
        image.src = source;
        image.alt = "매물 사진 " + (index + 1);
        image.loading = "lazy";
        preview.append(image);
        if (removePhoto) preview.append(button("사진 삭제", () => removePhoto(index)));
        return preview;
    }));
}

async function readPhoto(file) {
    if (file.size > photoLimitBytes) {
        const bitmap = await createImageBitmap(file);
        try {
            const canvas = node("canvas");
            const scale = Math.min(1, 1600 / Math.max(bitmap.width, bitmap.height));
            canvas.width = Math.max(1, Math.round(bitmap.width * scale));
            canvas.height = Math.max(1, Math.round(bitmap.height * scale));
            const context = canvas.getContext("2d");
            context.fillStyle = "#fff";
            context.fillRect(0, 0, canvas.width, canvas.height);
            context.drawImage(bitmap, 0, 0, canvas.width, canvas.height);
            file = await new Promise(resolve => canvas.toBlob(resolve, "image/jpeg", 0.8));
            if (!file || file.size > photoLimitBytes) throw new Error("사진을 줄이지 못했습니다. 작은 사진을 선택해 주세요.");
        } finally {
            bitmap.close();
        }
    }
    return new Promise((resolve, reject) => {
        const reader = new FileReader();
        reader.onload = () => resolve(reader.result);
        reader.onerror = () => reject(new Error("사진 파일을 읽을 수 없습니다."));
        reader.readAsDataURL(file);
    });
}

function updateListingNumbers() {
    listingEditors.forEach((editor, index) => {
        editor.heading.textContent = "매물 " + (index + 1);
    });
    byId("listing-add").disabled = listingEditors.length >= 10;
}

function addListing(listing = {}) {
    if (listingEditors.length >= 10) return;
    const card = node("article", undefined, "listing-note");
    const heading = node("h4");
    const header = node("div", undefined, "listing-note-header");
    const editor = {heading, photos: [...(listing.photos ?? [])], reading: false};
    header.append(heading, button("매물 삭제", () => {
        listingEditors = listingEditors.filter(item => item !== editor);
        card.remove();
        updateListingNumbers();
    }));
    card.append(header);

    const field = (label, element, value, maxLength) => {
        const wrapper = node("label", label);
        element.value = value ?? "";
        element.maxLength = maxLength;
        wrapper.append(element);
        card.append(wrapper);
        return element;
    };
    editor.title = field("매물 이름", node("input"), listing.title ?? "매물 " + (listingEditors.length + 1), 120);
    editor.title.required = true;
    editor.address = field("주소 (선택)", node("input"), listing.address, 200);
    editor.notes = field("현장 메모", node("textarea"), listing.notes, 2000);
    editor.notes.rows = 3;

    const photosInput = node("input");
    photosInput.type = "file";
    photosInput.accept = "image/jpeg,image/png,image/webp";
    photosInput.multiple = true;
    const photoLabel = node("label", "사진 추가 · 매물당 최대 3장");
    photoLabel.append(photosInput);
    const previews = node("div", undefined, "listing-photos");
    const error = node("p", "", "listing-photo-error");
    error.setAttribute("role", "status");
    const refresh = () => renderListingPhotos(previews, editor.photos, index => {
        editor.photos.splice(index, 1);
        refresh();
    });
    photosInput.onchange = async () => {
        const files = Array.from(photosInput.files);
        photosInput.value = "";
        if (!files.length) return;
        error.textContent = "";
        if (editor.photos.length + files.length > 3 || files.some(file =>
            !["image/jpeg", "image/png", "image/webp"].includes(file.type) || file.size > 20 * 1024 * 1024
        )) {
            error.textContent = "JPEG, PNG, WebP 파일을 장당 20MB까지, 매물별로 최대 3장 선택할 수 있습니다.";
            return;
        }
        editor.reading = true;
        photosInput.disabled = true;
        try {
            editor.photos.push(...await Promise.all(files.map(readPhoto)));
            refresh();
        } catch {
            error.textContent = "사진을 읽거나 줄이지 못했습니다. 다른 사진을 선택해 주세요.";
        } finally {
            editor.reading = false;
            photosInput.disabled = false;
        }
    };
    card.append(photoLabel, error, previews);
    listingEditors.push(editor);
    byId("listing-notes").append(card);
    updateListingNumbers();
    refresh();
}

function openVisit(candidate, report = null, runId = null) {
    visitTarget = report ? {report} : {candidate, runId};
    byId("visit-heading").textContent = report ? "답사 보고서 수정" : "답사 보고서 저장";
    byId("visit-title").value = report?.title ?? candidate.name + " 답사";
    const target = byId("visit-candidate");
    const options = report?.analysis?.candidates ?? [];
    target.replaceChildren(...options.map(item => {
        const option = node("option", item.name);
        option.value = item.candidate_id;
        return option;
    }));
    target.value = report?.visit.candidate_id ?? "";
    target.hidden = options.length < 2;
    byId("visit-candidate-label").hidden = target.hidden;
    byId("visit-date").value = report?.visit.date ?? seoulDate.format(new Date());
    document.querySelectorAll('[name="visit-status"]').forEach(input => {
        input.checked = input.value === (report?.visit_status ?? "scheduled");
    });
    byId("visit-memo").value = report?.memo ?? "";
    listingEditors = [];
    byId("listing-notes").replaceChildren();
    for (const listing of report?.listings ?? []) addListing(listing);
    updateListingNumbers();
    byId("visit-error").textContent = "";
    byId("visit-dialog").showModal();
}

async function loadReports(message = "", offset = reportOffset) {
    const version = ++reportVersion;
    const status = byId("report-status");
    status.textContent = message || "보고서를 불러오는 중입니다.";
    try {
        const page = await api.reports.list({limit: reportPageSize, offset});
        if (version !== reportVersion) return;
        if (!page.items.length && offset > 0) {
            await loadReports(message, Math.max(0, offset - reportPageSize));
            return;
        }
        reportOffset = offset;
        const items = page.items.map(report => {
            const item = node("article", undefined, "report");
            item.append(node("h2", report.title), node("p", report.visit.date + " · " + visitLabels[report.visit_status], "subtle"));
            if (report.memo) item.append(node("p", report.memo));
            const details = node("div");
            const actions = node("div", undefined, "button-row");
            actions.append(button("기록 보기", async () => {
                try {
                    const full = await api.reports.get(report.report_id);
                    const candidate = full.analysis.candidates?.find(row => row.candidate_id === full.visit.candidate_id);
                    details.replaceChildren(node("p", candidate ? candidate.name + " · 경쟁 점포 " + candidate.competitor_count + "곳" : "저장된 후보 근거를 확인할 수 없습니다."));
                    if (candidate) details.append(marketEvidence(candidate));
                    for (const listing of full.listings ?? []) {
                        const note = node("article", undefined, "listing-note");
                        note.append(node("h3", listing.title));
                        if (listing.address) note.append(node("p", listing.address));
                        if (listing.notes) note.append(node("p", listing.notes));
                        const photos = node("div", undefined, "listing-photos");
                        renderListingPhotos(photos, listing.photos);
                        note.append(photos);
                        details.append(note);
                    }
                } catch (error) { status.textContent = error.message; }
            }), button("수정", async () => {
                try {
                    const full = await api.reports.get(report.report_id);
                    if (!byId("visit-dialog").open) openVisit(null, full);
                } catch (error) { status.textContent = error.message; }
            }), button("삭제", async () => {
                if (!window.confirm("이 보고서를 삭제할까요?")) return;
                try {
                    await api.reports.remove(report.report_id);
                    await loadReports("보고서를 삭제했습니다.");
                } catch (error) { status.textContent = error.message; }
            }));
            item.append(details, actions);
            return item;
        });
        const pagination = node("div", undefined, "button-row");
        if (offset > 0) pagination.append(button("이전", () => loadReports("", offset - reportPageSize)));
        if (offset + page.items.length < page.total) pagination.append(button("다음", () => loadReports("", offset + reportPageSize)));
        if (pagination.children.length) items.push(pagination);
        byId("report-list").replaceChildren(...items);
        status.textContent = message || (page.total ? "보고서 " + page.total + "건" : "저장한 보고서가 없습니다.");
    } catch (error) { if (version === reportVersion) status.textContent = error.message; }
}

function route() {
    const reports = location.hash === "#reports";
    byId("analysis").hidden = reports;
    byId("reports").hidden = !reports;
    byId("analysis-link").setAttribute("aria-current", reports ? "false" : "page");
    byId("reports-link").setAttribute("aria-current", reports ? "page" : "false");
    if (reports) loadReports();
    else requestAnimationFrame(() => renderedMaps.forEach(map => map.resize()));
}

byId("sample-button").onclick = () => analyze("수성못 분석 예시 보기", true);
byId("request-form").onsubmit = event => {
    event.preventDefault();
    const input = byId("message");
    const message = input.value.trim();
    if (!message || busy) return;
    input.value = "";
    analyze(message);
};
for (const chip of document.querySelectorAll("[data-condition]")) {
    chip.addEventListener("click", () => {
        const input = byId("message");
        const draft = input.value.trimEnd();
        const condition = chip.dataset.condition;
        if (!draft.includes(condition)) {
            const separator = !draft ? "" : /[.!?。！？]$/.test(draft) ? " " : ". ";
            input.value = draft + separator + condition;
        }
        input.focus();
        input.setSelectionRange(input.value.length, input.value.length);
    });
}
byId("my-chat").addEventListener("click", () => requestAnimationFrame(() => byId("message").focus()));
byId("message").addEventListener("keydown", event => {
    if (event.key === "Enter" && !event.shiftKey && !event.isComposing && event.keyCode !== 229) {
        event.preventDefault();
        byId("request-form").requestSubmit();
    }
});
byId("reset-button").onclick = () => {
    result = null;
    renderedMaps.clear();
    byId("message").placeholder = "희망 지역과 업종을 입력해 주세요.";
    byId("message").value = "";
    const welcome = byId("chat-welcome");
    byId("conversation").replaceChildren(welcome);
    welcome.hidden = false;
    byId("reset-button").hidden = true;
    byId("message").focus();
};
byId("visit-cancel").onclick = () => byId("visit-dialog").close();
byId("listing-add").onclick = () => addListing();
byId("visit-form").onsubmit = async event => {
    event.preventDefault();
    const {report, candidate, runId} = visitTarget;
    if (listingEditors.some(editor => editor.reading)) {
        byId("visit-error").textContent = "사진을 읽고 있습니다. 잠시 후 저장해 주세요.";
        return;
    }
    let photoBytes = 0;
    for (const editor of listingEditors) {
        for (const photo of editor.photos) {
            const encoded = photo.split(",", 2)[1];
            photoBytes += encoded.length * 3 / 4 - (encoded.match(/=+$/)?.[0].length ?? 0);
        }
    }
    if (photoBytes > reportPhotoLimitBytes) {
        byId("visit-error").textContent = "보고서당 사진 용량은 총 8MB까지입니다.";
        return;
    }
    const date = byId("visit-date").value;
    const payload = {
        title: byId("visit-title").value.trim(), memo: byId("visit-memo").value.trim() || null,
        visit_status: document.querySelector('[name="visit-status"]:checked').value,
        listings: listingEditors.map(editor => ({
            title: editor.title.value.trim(), address: editor.address.value.trim() || null,
            notes: editor.notes.value.trim() || null, photos: editor.photos,
        })),
    };
    const candidateId = byId("visit-candidate").value || report?.visit.candidate_id || candidate?.candidate_id;
    if (!report || report.visit.date !== date || report.visit.candidate_id !== candidateId) {
        payload.visit = {...report?.visit, candidate_id: candidateId, date};
    }
    const submit = byId("visit-save");
    submit.disabled = true;
    try {
        const saved = report ? await api.reports.update(report.report_id, payload) : await api.reports.create({...payload, run_id: runId});
        const message = saved.conflicts.length ? "저장했습니다. 시간이 겹치는 답사 일정 " + saved.conflicts.length + "건이 있습니다." : "보고서를 저장했습니다.";
        byId("visit-dialog").close();
        if (report) await loadReports(message);
        else {
            addMessage("assistant", message);
        }
    } catch (error) {
        byId("visit-error").textContent = error.message;
    } finally {
        submit.disabled = false;
    }
};
window.addEventListener("hashchange", route);
route();
