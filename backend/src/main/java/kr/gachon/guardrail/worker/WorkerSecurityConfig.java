package kr.gachon.guardrail.worker;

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
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.core.annotation.Order;
import org.springframework.http.HttpMethod;
import org.springframework.security.authentication.UsernamePasswordAuthenticationToken;
import org.springframework.security.core.authority.SimpleGrantedAuthority;
import org.springframework.security.core.context.SecurityContextHolder;
import org.springframework.security.config.annotation.web.builders.HttpSecurity;
import org.springframework.security.config.annotation.web.configurers.AbstractHttpConfigurer;
import org.springframework.security.config.http.SessionCreationPolicy;
import org.springframework.security.web.SecurityFilterChain;
import org.springframework.security.web.authentication.UsernamePasswordAuthenticationFilter;
import org.springframework.web.filter.OncePerRequestFilter;

/** Separate chain: a user JWT never authenticates an internal request. */
@Configuration
public class WorkerSecurityConfig {
    @Bean @Order(1)
    SecurityFilterChain workerSecurity(HttpSecurity http, WorkerSettings settings, ApiErrorWriter errors) throws Exception {
        return http.securityMatcher("/internal/**")
                .csrf(AbstractHttpConfigurer::disable).httpBasic(AbstractHttpConfigurer::disable)
                .formLogin(AbstractHttpConfigurer::disable).logout(AbstractHttpConfigurer::disable)
                .requestCache(AbstractHttpConfigurer::disable)
                .sessionManagement(session -> session.sessionCreationPolicy(SessionCreationPolicy.STATELESS))
                .authorizeHttpRequests(auth -> auth
                        .requestMatchers(HttpMethod.GET, "/internal/check-tasks/next").hasRole("WORKER")
                        .requestMatchers(HttpMethod.POST, "/internal/check-tasks/{taskId}/results").hasRole("WORKER")
                        .anyRequest().denyAll())
                .exceptionHandling(e -> e.authenticationEntryPoint((q,r,x) -> errors.write(r, ApiError.WORKER_KEY))
                        .accessDeniedHandler((q,r,x) -> errors.write(r, ApiError.FORBIDDEN)))
                .addFilterBefore(new KeyFilter(settings, errors), UsernamePasswordAuthenticationFilter.class).build();
    }

    static class KeyFilter extends OncePerRequestFilter {
        private final WorkerSettings settings;
        private final ApiErrorWriter errors;
        KeyFilter(WorkerSettings settings, ApiErrorWriter errors) { this.settings=settings; this.errors=errors; }
        @Override protected void doFilterInternal(HttpServletRequest q, HttpServletResponse r, FilterChain chain)
                throws ServletException, IOException {
            if (!settings.enabled) { errors.write(r, ApiError.FORBIDDEN); return; }
            if (Collections.list(q.getHeaders("X-Internal-Key")).size()!=1
                    || !settings.accepts(q.getHeader("X-Internal-Key"))) { errors.write(r, ApiError.WORKER_KEY); return; }
            HttpServletRequest request = q;
            if ("POST".equals(q.getMethod())) {
                if (q.getContentLengthLong()>65536) { errors.write(r,ApiError.WORKER_SIZE); return; }
                byte[] body=q.getInputStream().readNBytes(65537);
                if (body.length>65536) { errors.write(r,ApiError.WORKER_SIZE); return; }
                request=new HttpServletRequestWrapper(q) {
                    @Override public ServletInputStream getInputStream() {
                        var input=new ByteArrayInputStream(body);
                        return new ServletInputStream() {
                            @Override public int read() { return input.read(); }
                            @Override public boolean isFinished() { return input.available()==0; }
                            @Override public boolean isReady() { return true; }
                            @Override public void setReadListener(ReadListener listener) { throw new UnsupportedOperationException(); }
                        };
                    }
                };
            }
            var context=SecurityContextHolder.createEmptyContext();
            context.setAuthentication(new UsernamePasswordAuthenticationToken("internal-worker",null,
                    List.of(new SimpleGrantedAuthority("ROLE_WORKER"))));
            SecurityContextHolder.setContext(context);
            try { chain.doFilter(request,r); } finally { SecurityContextHolder.clearContext(); }
        }
    }
}
