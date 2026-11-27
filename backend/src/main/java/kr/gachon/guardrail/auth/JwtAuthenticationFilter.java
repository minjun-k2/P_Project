package kr.gachon.guardrail.auth;

import jakarta.servlet.FilterChain;
import jakarta.servlet.ServletException;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import java.io.IOException;
import java.util.List;
import kr.gachon.guardrail.common.ApiError;
import kr.gachon.guardrail.common.ApiErrorWriter;
import kr.gachon.guardrail.common.ApiException;
import org.springframework.security.authentication.UsernamePasswordAuthenticationToken;
import org.springframework.security.core.authority.SimpleGrantedAuthority;
import org.springframework.security.core.context.SecurityContextHolder;
import org.springframework.web.filter.OncePerRequestFilter;

public class JwtAuthenticationFilter extends OncePerRequestFilter {
    private final AccountService accounts;
    private final ApiErrorWriter errors;

    public JwtAuthenticationFilter(AccountService accounts, ApiErrorWriter errors) {
        this.accounts = accounts;
        this.errors = errors;
    }

    @Override
    protected boolean shouldNotFilter(HttpServletRequest request) {
        String path = request.getServletPath();
        String method = request.getMethod();
        return ("GET".equals(method) && (path.equals("/actuator/health")
                || path.startsWith("/actuator/health/") || path.equals("/api/users/login-id-availability")))
                || ("POST".equals(method) && (path.equals("/api/users") || path.equals("/api/auth/tokens")))
                || ("PUT".equals(method) && path.equals("/api/auth/tokens"));
    }

    @Override
    protected void doFilterInternal(HttpServletRequest request, HttpServletResponse response, FilterChain chain)
            throws ServletException, IOException {
        String header = request.getHeader("Authorization");
        if (header != null) {
            try {
                if (!header.regionMatches(true, 0, "Bearer ", 0, 7)
                        || java.util.Collections.list(request.getHeaders("Authorization")).size() != 1) {
                    throw new ApiException(ApiError.TOKEN);
                }
                AuthenticatedUser user = accounts.authenticate(header.substring(7));
                var authentication = new UsernamePasswordAuthenticationToken(user, null,
                        List.of(new SimpleGrantedAuthority("ROLE_" + user.role())));
                SecurityContextHolder.getContext().setAuthentication(authentication);
            } catch (ApiException exception) {
                errors.write(response, exception.error);
                return;
            } catch (RuntimeException exception) {
                errors.write(response, ApiError.INTERNAL);
                return;
            }
        }
        chain.doFilter(request, response);
    }
}
