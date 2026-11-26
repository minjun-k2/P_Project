package kr.gachon.guardrail.common;

import java.util.LinkedHashMap;
import java.util.Map;

public final class ApiResponse {
    private ApiResponse() {}

    public static Map<String, Object> of(int code, String message, Object... fields) {
        Map<String, Object> response = new LinkedHashMap<>();
        response.put("result_code", code);
        response.put("result_msg", message);
        for (int i = 0; i < fields.length; i += 2) {
            response.put((String) fields[i], fields[i + 1]);
        }
        return response;
    }

    public static Map<String, Object> ok(Object... fields) {
        return of(200, "OK", fields);
    }
}
