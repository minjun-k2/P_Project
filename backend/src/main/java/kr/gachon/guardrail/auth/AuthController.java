package kr.gachon.guardrail.auth;

import jakarta.validation.Valid;
import java.util.Map;
import kr.gachon.guardrail.common.ApiResponse;
import org.springframework.security.core.annotation.AuthenticationPrincipal;
import org.springframework.web.bind.annotation.DeleteMapping;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.PutMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

@RestController
@RequestMapping("/api/auth/tokens")
public class AuthController {
    private final AccountService accounts;

    public AuthController(AccountService accounts) {
        this.accounts = accounts;
    }

    @PostMapping
    Map<String, Object> login(@Valid @RequestBody AuthRequests.Login request) {
        return accounts.login(request);
    }

    @PutMapping
    Map<String, Object> refresh(@RequestBody AuthRequests.Refresh request) {
        return accounts.refresh(request.refreshToken());
    }

    @DeleteMapping
    Map<String, Object> logout(@AuthenticationPrincipal AuthenticatedUser user) {
        accounts.logout(user);
        return ApiResponse.ok();
    }
}
