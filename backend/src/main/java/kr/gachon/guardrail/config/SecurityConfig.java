package kr.gachon.guardrail.config;

import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.http.HttpMethod;
import kr.gachon.guardrail.auth.AccountService;
import kr.gachon.guardrail.auth.JwtAuthenticationFilter;
import kr.gachon.guardrail.common.ApiError;
import kr.gachon.guardrail.common.ApiErrorWriter;
import org.springframework.security.authorization.AuthorityAuthorizationManager;
import org.springframework.security.authorization.AuthorizationManagers;
import org.springframework.security.authorization.AuthorizationDecision;
import org.springframework.security.config.annotation.web.builders.HttpSecurity;
import org.springframework.security.config.annotation.web.configurers.AbstractHttpConfigurer;
import org.springframework.security.config.http.SessionCreationPolicy;
import org.springframework.security.web.SecurityFilterChain;
import org.springframework.security.web.authentication.UsernamePasswordAuthenticationFilter;
import org.springframework.security.crypto.bcrypt.BCryptPasswordEncoder;
import org.springframework.security.crypto.password.PasswordEncoder;

@Configuration
public class SecurityConfig {

    @Bean
    SecurityFilterChain securityFilterChain(HttpSecurity http, AccountService accounts, ApiErrorWriter errors) throws Exception {
        return http
                // Tokens are sent only via Authorization headers, never cookies.
                .csrf(AbstractHttpConfigurer::disable)
                .authorizeHttpRequests(authorize -> authorize
                        .requestMatchers(HttpMethod.GET, "/actuator/health", "/actuator/health/**")
                        .permitAll()
                        .requestMatchers(HttpMethod.GET, "/api/users/login-id-availability").permitAll()
                        .requestMatchers(HttpMethod.POST, "/api/users", "/api/auth/tokens").permitAll()
                        .requestMatchers(HttpMethod.PUT, "/api/auth/tokens").permitAll()
                        .requestMatchers(HttpMethod.DELETE, "/api/auth/tokens", "/api/users/me").authenticated()
                        .requestMatchers(HttpMethod.GET, "/api/users/me").authenticated()
                        .requestMatchers(HttpMethod.PUT, "/api/users/me", "/api/users/me/password").authenticated()
                        .requestMatchers(HttpMethod.POST, "/api/consultations", "/api/consultations/{sessionId}/messages").hasRole("USER")
                        .requestMatchers(HttpMethod.POST, "/api/paste-checks").hasRole("USER")
                        .requestMatchers(HttpMethod.POST, "/api/reports").hasRole("USER")
                        .requestMatchers(HttpMethod.GET, "/api/users/me/reports", "/api/users/me/reports/{reportId}",
                                "/api/checks/{checkId}/report-targets").hasRole("USER")
                        .requestMatchers(HttpMethod.GET, "/api/paste-checks").hasRole("USER")
                        .requestMatchers(HttpMethod.DELETE, "/api/paste-checks", "/api/paste-checks/{checkId}").hasRole("USER")
                        .requestMatchers(HttpMethod.GET, "/api/consultations", "/api/consultations/{sessionId}", "/api/checks/{checkId}").hasRole("USER")
                        .requestMatchers(HttpMethod.PUT, "/api/consultations/{sessionId}").hasRole("USER")
                        .requestMatchers(HttpMethod.DELETE, "/api/consultations", "/api/consultations/{sessionId}").hasRole("USER")
                        // MLOps 관리자 화면 (mlops 패키지). 나머지 관리자 기능은 구현 전까지 막아 둔다
                        .requestMatchers(HttpMethod.GET, "/api/admin/model-versions", "/api/admin/model-versions/{versionId}",
                                "/api/admin/training-jobs", "/api/admin/training-jobs/{jobId}", "/api/admin/workers",
                                "/api/admin/dashboard", "/api/admin/evidence-documents").hasRole("ADMIN")
                        .requestMatchers(HttpMethod.POST, "/api/admin/model-versions/{versionId}/promotion",
                                "/api/admin/models/{model}/rollback", "/api/admin/training-jobs",
                                "/api/admin/evidence-documents", "/api/admin/evidence-documents/reindex").hasRole("ADMIN")
                        .requestMatchers(HttpMethod.DELETE, "/api/admin/evidence-documents/{documentId}").hasRole("ADMIN")
                        // Role boundaries are declared, but these features remain disabled until implemented.
                        .requestMatchers("/api/admin/**").access(AuthorizationManagers.allOf(
                                AuthorityAuthorizationManager.hasRole("ADMIN"),
                                (authentication, context) -> new AuthorizationDecision(false)))
                        .requestMatchers("/api/company/**").access(AuthorizationManagers.allOf(
                                AuthorityAuthorizationManager.hasRole("COMPANY"),
                                (authentication, context) -> new AuthorizationDecision(false)))
                        .anyRequest().denyAll())
                .formLogin(AbstractHttpConfigurer::disable)
                .httpBasic(AbstractHttpConfigurer::disable)
                .logout(AbstractHttpConfigurer::disable)
                .requestCache(AbstractHttpConfigurer::disable)
                .sessionManagement(session -> session.sessionCreationPolicy(SessionCreationPolicy.STATELESS))
                .exceptionHandling(exceptions -> exceptions
                        .authenticationEntryPoint((request, response, exception) -> errors.write(response, ApiError.TOKEN))
                        .accessDeniedHandler((request, response, exception) -> errors.write(response, ApiError.FORBIDDEN)))
                .addFilterBefore(new JwtAuthenticationFilter(accounts, errors), UsernamePasswordAuthenticationFilter.class)
                .build();
    }

    @Bean
    static PasswordEncoder passwordEncoder() {
        return new BCryptPasswordEncoder();
    }
}
