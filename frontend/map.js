let sdkLoading;

function loadSdk(key) {
    sdkLoading ??= new Promise((resolve, reject) => {
        const script = document.createElement("script");
        const timer = setTimeout(() => reject(new Error("지도 응답 시간이 초과됐습니다.")), 12000);
        script.src = "https://dapi.kakao.com/v2/maps/sdk.js?" + new URLSearchParams({appkey: key, autoload: "false"});
        script.onerror = () => {
            clearTimeout(timer);
            reject(new Error("카카오 지도 SDK를 불러오지 못했습니다."));
        };
        script.onload = () => {
            if (!window.kakao?.maps?.load) {
                script.onerror();
                return;
            }
            window.kakao.maps.load(() => {
                clearTimeout(timer);
                resolve(window.kakao.maps);
            });
        };
        document.head.append(script);
    }).catch(error => {
        sdkLoading = undefined;
        throw error;
    });
    return sdkLoading;
}

export async function createMap(element, key, onSelect) {
    const maps = await loadSdk(key);
    const initial = new maps.LatLng(37.5716228, 126.976788);
    const initialLevel = 4;
    const map = new maps.Map(element, {center: initial, level: initialLevel});
    map.addControl(new maps.ZoomControl(), maps.ControlPosition.RIGHT);
    let pins = [];
    let highlight = [];

    function select(candidate, radius, pan = true) {
        highlight.forEach(layer => layer.setMap(null));
        highlight = [];
        pins.forEach(({id, button}) => {
            button.classList.toggle("selected", id === candidate?.candidate_id);
            button.setAttribute("aria-pressed", String(id === candidate?.candidate_id));
        });
        if (!candidate) return;
        const position = new maps.LatLng(candidate.lat, candidate.lng);
        radius = candidate.search_radius_m ?? radius;
        if (radius) {
            highlight.push(new maps.Circle({
                map, center: position, radius, strokeWeight: 2, strokeColor: "#087f81",
                strokeOpacity: 0.65, fillColor: "#1ab5b2", fillOpacity: 0.12,
            }));
        }
        const station = candidate.evidence?.nearby_stations?.data?.places?.[0];
        if (station) {
            const label = document.createElement("span");
            label.className = "map-station";
            label.textContent = station.name;
            highlight.push(new maps.CustomOverlay({
                map, content: label, position: new maps.LatLng(station.lat, station.lng), yAnchor: 1.05,
            }));
        }
        if (pan) map.panTo(position);
    }

    return {
        resize: () => map.relayout(),
        select,
        render(candidates, active, radius) {
            pins.forEach(({overlay}) => overlay.setMap(null));
            const bounds = new maps.LatLngBounds();
            pins = candidates.map((candidate, index) => {
                const position = new maps.LatLng(candidate.lat, candidate.lng);
                const button = document.createElement("button");
                button.type = "button";
                button.className = "map-pin";
                button.textContent = pinLabel(index);
                button.setAttribute("aria-label", candidate.name);
                button.onclick = () => onSelect(candidate.candidate_id, true);
                const overlay = new maps.CustomOverlay({map, position, content: button, clickable: true, zIndex: 2});
                bounds.extend(position);
                return {id: candidate.candidate_id, overlay, button};
            });
            if (pins.length > 1) map.setBounds(bounds, 50, 50, 50, 50);
            else if (pins.length === 1) {
                map.setCenter(bounds.getSouthWest());
                map.setLevel(4);
            } else {
                map.setCenter(initial);
                map.setLevel(initialLevel);
            }
            select(active, radius, false);
        },
    };
}

export function pinLabel(index) {
    return index < 26 ? String.fromCharCode(65 + index) : String(index + 1);
}
