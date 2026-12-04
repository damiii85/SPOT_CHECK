export class ApiError extends Error {
    constructor(status, code, message) {
        super(message);
        this.name = "ApiError";
        this.status = status;
        this.code = code;
    }
}

async function request(path, { method = "GET", body, signal } = {}) {
    let response;
    try {
        response = await fetch(path, {
            method,
            signal,
            headers: {
                Accept: "application/json",
                ...(body === undefined ? {} : { "Content-Type": "application/json" }),
            },
            body: body === undefined ? undefined : JSON.stringify(body),
        });
    } catch (error) {
        if (signal?.aborted || error.name === "AbortError") throw error;
        throw new ApiError(0, "NETWORK_ERROR", "서버에 연결할 수 없습니다.");
    }

    if (response.status === 204) return;

    let payload;
    try {
        payload = await response.json();
    } catch (error) {
        if (signal?.aborted || error.name === "AbortError") throw error;
        throw new ApiError(response.status, "INVALID_RESPONSE", "서버 응답을 읽을 수 없습니다.");
    }

    if (!response.ok) {
        throw new ApiError(
            response.status,
            payload?.error?.code ?? `HTTP_${response.status}`,
            payload?.error?.message ?? "요청을 처리하지 못했습니다.",
        );
    }
    return payload;
}

function page(path, { limit = 20, offset = 0, signal } = {}) {
    const query = new URLSearchParams({ limit, offset });
    return request(`${path}?${query}`, { signal });
}

export const api = {
    mapConfig: () => request("/api/map-config"),
    health: (signal) => request("/health", { signal }),
    chat: (body, signal) => request("/api/chat", { method: "POST", body, signal }),
    sample: (signal) => request("/api/chat/sample", {method: "POST", signal}),
    reports: {
        list: (options) => page("/api/reports", options),
        get: (id, signal) => request(`/api/reports/${encodeURIComponent(id)}`, { signal }),
        create: (body, signal) => request("/api/reports", { method: "POST", body, signal }),
        update: (id, body, signal) => request(`/api/reports/${encodeURIComponent(id)}`, {
            method: "PATCH", body, signal,
        }),
        remove: (id, signal) => request(`/api/reports/${encodeURIComponent(id)}`, {
            method: "DELETE", signal,
        }),
    },
    logs: {
        list: (options) => page("/api/logs", options),
        get: (id, signal) => request(`/api/logs/${encodeURIComponent(id)}`, { signal }),
        remove: (id, signal) => request(`/api/logs/${encodeURIComponent(id)}`, {
            method: "DELETE", signal,
        }),
    },
};
