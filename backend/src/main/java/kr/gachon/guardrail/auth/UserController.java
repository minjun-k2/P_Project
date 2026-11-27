package kr.gachon.guardrail.auth;

import jakarta.validation.Valid;
import jakarta.validation.constraints.Pattern;
import java.util.Map;
import kr.gachon.guardrail.common.ApiResponse;
import org.springframework.http.HttpStatus;
import org.springframework.security.core.annotation.AuthenticationPrincipal;
import org.springframework.validation.annotation.Validated;
import org.springframework.web.bind.annotation.DeleteMapping;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.PutMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.ResponseStatus;
import org.springframework.web.bind.annotation.RestController;

@Validated
@RestController
@RequestMapping("/api/users")
public class UserController {
    private final AccountService accounts;

    public UserController(AccountService accounts) {
        this.accounts = accounts;
    }

    @GetMapping("/login-id-availability")
    Map<String, Object> availability(@RequestParam("login_id") @Pattern(regexp = "[A-Za-z0-9]{4,20}") String loginId) {
        return ApiResponse.ok("available", accounts.available(loginId));
    }

    @PostMapping
    @ResponseStatus(HttpStatus.CREATED)
    Map<String, Object> signup(@Valid @RequestBody AuthRequests.Signup request) {
        return ApiResponse.of(201, "가입 완료", "user_id", accounts.signup(request));
    }

    @GetMapping("/me")
    Map<String, Object> me(@AuthenticationPrincipal AuthenticatedUser user) {
        return accounts.me(user);
    }

    @PutMapping("/me")
    Map<String, Object> update(@AuthenticationPrincipal AuthenticatedUser user,
                             @Valid @RequestBody AuthRequests.Profile request) {
        accounts.update(user, request);
        return ApiResponse.ok();
    }

    @PutMapping("/me/password")
    Map<String, Object> password(@AuthenticationPrincipal AuthenticatedUser user,
                               @Valid @RequestBody AuthRequests.Password request) {
        accounts.changePassword(user, request);
        return ApiResponse.of(200, "다시 로그인해 주세요");
    }

    @DeleteMapping("/me")
    Map<String, Object> withdraw(@AuthenticationPrincipal AuthenticatedUser user,
                               @Valid @RequestBody AuthRequests.Withdrawal request) {
        accounts.withdraw(user, request.password());
        return ApiResponse.of(200, "탈퇴 완료");
    }
}
