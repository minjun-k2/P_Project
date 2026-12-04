package kr.gachon.guardrail.mlops;

import jakarta.servlet.FilterChain;
import jakarta.servlet.ReadListener;
import jakarta.servlet.ServletException;
import jakarta.servlet.ServletInputStream;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletRequestWrapper;
import jakarta.servlet.http.HttpServletResponse;
import java.io.ByteArrayInputStream;
import java.io.IOException;
import java.util.Collections;
import java.util.List;
import kr.gachon.guardrail.common.ApiError;
import kr.gachon.guardrail.common.ApiErrorWriter;
import kr.gachon.guardrail.worker.WorkerSettings;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.core.annotation.Order;
import org.springframework.http.HttpMethod;
import org.springframework.security.authentication.UsernamePasswordAuthenticationToken;
import org.springframework.security.config.annotation.web.builders.HttpSecurity;
import org.springframework.security.config.annotation.web.configurers.AbstractHttpConfigurer;
import org.springframework.security.config.http.SessionCreationPolicy;
import org.springframework.security.core.authority.SimpleGrantedAuthority;
import org.springframework.security.core.context.SecurityContextHolder;
import org.springframework.security.web.SecurityFilterChain;
import org.springframework.security.web.authentication.UsernamePasswordAuthenticationFilter;
import org.springframework.web.filter.OncePerRequestFilter;

/**
 * /internal/mlops/** 전용 체인 (워커 체인 /internal/** 보다 먼저 본다).
 * X-Internal-Key가 워커 키면 WORKER(운영 버전 조회·재로드 보고), 학습 키면 TRAINER(버전 등록·근거 올리기·재학습 작업).
 * 사용자 JWT로는 들어올 수 없다. 외부 Nginx에서 /internal/은 막혀 있으므로 학습 쪽은 SSH 터널·내부망에서 부른다.
 */
@Configuration
public class MlopsSecurityConfig {
    /** 근거 문단 올리기(500문단씩)를 받으려고 워커 결과(64KiB)보다 크게 둔다 */
    static final long MAX_BODY = 4L * 1024 * 1024;

    @Bean @Order(0)
    SecurityFilterChain mlopsSecurity(HttpSecurity http, WorkerSettings worker, MlopsSettings mlops, ApiErrorWriter errors)
            throws Exception {
        return http.securityMatcher("/internal/mlops/**")
                .csrf(AbstractHttpConfigurer::disable).httpBasic(AbstractHttpConfigurer::disable)
                .formLogin(AbstractHttpConfigurer::disable).logout(AbstractHttpConfigurer::disable)
                .requestCache(AbstractHttpConfigurer::disable)
                .sessionManagement(s -> s.sessionCreationPolicy(SessionCreationPolicy.STATELESS))
                .authorizeHttpRequests(auth -> auth
                        .requestMatchers(HttpMethod.GET, "/internal/mlops/active-versions").hasRole("WORKER")
                        .requestMatchers(HttpMethod.POST, "/internal/mlops/reloads", "/internal/mlops/heartbeat").hasRole("WORKER")
                        .requestMatchers(HttpMethod.POST, "/internal/mlops/model-versions",
                                "/internal/mlops/model-versions/{versionId}/evidence",
                                "/internal/mlops/training-jobs/{jobId}/events").hasRole("TRAINER")
                        .requestMatchers(HttpMethod.GET, "/internal/mlops/training-jobs/next", "/internal/mlops/evidence-documents/pending").hasRole("TRAINER")
                        .anyRequest().denyAll())
                .exceptionHandling(e -> e.authenticationEntryPoint((q, r, x) -> errors.write(r, ApiError.WORKER_KEY))
                        .accessDeniedHandler((q, r, x) -> errors.write(r, ApiError.FORBIDDEN)))
                .addFilterBefore(new KeyFilter(worker, mlops, errors), UsernamePasswordAuthenticationFilter.class)
                .build();
    }

    static class KeyFilter extends OncePerRequestFilter {
        private final WorkerSettings worker;
        private final MlopsSettings mlops;
        private final ApiErrorWriter errors;

        KeyFilter(WorkerSettings worker, MlopsSettings mlops, ApiErrorWriter errors) {
            this.worker = worker; this.mlops = mlops; this.errors = errors;
        }

        @Override
        protected void doFilterInternal(HttpServletRequest q, HttpServletResponse r, FilterChain chain)
                throws ServletException, IOException {
            if (Collections.list(q.getHeaders("X-Internal-Key")).size() != 1) { errors.write(r, ApiError.WORKER_KEY); return; }
            String key = q.getHeader("X-Internal-Key");
            String role = worker.accepts(key) ? "ROLE_WORKER" : mlops.acceptsTraining(key) ? "ROLE_TRAINER" : null;
            if (role == null) { errors.write(r, ApiError.WORKER_KEY); return; }
            if (q.getContentLengthLong() > MAX_BODY) { errors.write(r, ApiError.WORKER_SIZE); return; }
            HttpServletRequest request = q;
            if ("POST".equals(q.getMethod())) {
                // Content-Length is absent for chunked requests. Bound the bytes actually read too.
                byte[] body = q.getInputStream().readNBytes((int) MAX_BODY + 1);
                if (body.length > MAX_BODY) { errors.write(r, ApiError.WORKER_SIZE); return; }
                request = new HttpServletRequestWrapper(q) {
                    @Override public ServletInputStream getInputStream() {
                        var input = new ByteArrayInputStream(body);
                        return new ServletInputStream() {
                            @Override public int read() { return input.read(); }
                            @Override public boolean isFinished() { return input.available() == 0; }
                            @Override public boolean isReady() { return true; }
                            @Override public void setReadListener(ReadListener listener) { throw new UnsupportedOperationException(); }
                        };
                    }
                };
            }
            var context = SecurityContextHolder.createEmptyContext();
            context.setAuthentication(new UsernamePasswordAuthenticationToken("internal-" + role.substring(5).toLowerCase(),
                    null, List.of(new SimpleGrantedAuthority(role))));
            SecurityContextHolder.setContext(context);
            try { chain.doFilter(request, r); } finally { SecurityContextHolder.clearContext(); }
        }
    }
}
