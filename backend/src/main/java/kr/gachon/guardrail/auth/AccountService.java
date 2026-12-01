package kr.gachon.guardrail.auth;

import java.sql.SQLException;
import java.time.LocalDateTime;
import java.time.ZoneId;
import java.time.ZoneOffset;
import java.util.Map;
import java.util.Set;
import java.util.UUID;
import kr.gachon.guardrail.common.ApiError;
import kr.gachon.guardrail.common.ApiException;
import kr.gachon.guardrail.common.ApiResponse;
import org.springframework.dao.DataIntegrityViolationException;
import org.springframework.security.crypto.password.PasswordEncoder;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.transaction.annotation.Propagation;

@Service
public class AccountService {
    private final UserRepository users;
    private final JwtService jwt;
    private final PasswordEncoder passwords;
    private final WithdrawalCleanup cleanup;
    private final String missingAccountHash;
    private static final Set<String> ROLES = Set.of("USER", "COMPANY", "REVIEWER", "ADMIN");

    public AccountService(UserRepository users, JwtService jwt, PasswordEncoder passwords,
                          WithdrawalCleanup cleanup) {
        this.users = users;
        this.jwt = jwt;
        this.passwords = passwords;
        this.cleanup = cleanup;
        this.missingAccountHash = passwords.encode(UUID.randomUUID().toString());
    }

    @Transactional(readOnly = true)
    public boolean available(String loginId) {
        return !users.existsByLoginId(loginId);
    }

    @Transactional
    public long signup(AuthRequests.Signup request) {
        if (request.agreements() == null || !request.agreements().accepted()) {
            throw new ApiException(ApiError.AGREEMENTS);
        }
        passwordRule(request.password(), "USER");
        if (request.nickname() != null) nicknameRule(request.nickname());
        UserAccount user = new UserAccount();
        user.loginId = request.loginId();
        user.passwordHash = passwords.encode(request.password());
        user.nickname = request.nickname() == null ? request.loginId() : request.nickname();
        user.role = "USER";
        user.termsAgreedAt = now();
        user.privacyAgreed = Boolean.TRUE.equals(request.saveHistory()) ? "Y" : "N";
        user.agreedAt = now();
        user.status = "ACTIVE";
        user.loginFailCount = 0;
        user.createdAt = now();
        user.updatedAt = user.createdAt;
        try {
            return users.saveAndFlush(user).id;
        } catch (DataIntegrityViolationException exception) {
            if (exception.getMostSpecificCause() instanceof SQLException sql && sql.getErrorCode() == 1062) {
                throw new ApiException(ApiError.DUPLICATE_ID);
            }
            throw exception;
        }
    }

    // Failed-password counters and locks must commit even when returning 605/606.
    @Transactional(noRollbackFor = ApiException.class)
    public Map<String, Object> login(AuthRequests.Login request) {
        UserAccount user = users.lockByLoginId(request.loginId()).orElse(null);
        if (user == null) {
            passwords.matches(request.password(), missingAccountHash);
            throw new ApiException(ApiError.LOGIN);
        }
        accountState(user);
        if ("LOCKED".equals(user.status)) {
            user.status = "ACTIVE";
            user.lockedUntil = null;
            user.loginFailCount = 0;
        }
        if (!passwords.matches(request.password(), user.passwordHash)) {
            user.loginFailCount = (byte) Math.min(5, user.loginFailCount + 1);
            user.updatedAt = now();
            if (user.loginFailCount >= 5) {
                user.status = "LOCKED";
                user.lockedUntil = now().plusMinutes(10);
                user.refreshTokenHash = null;
                throw new ApiException(ApiError.LOCKED);
            }
            throw new ApiException(ApiError.LOGIN);
        }
        user.loginFailCount = 0;
        user.lockedUntil = null;
        user.status = "ACTIVE";
        user.lastLoginAt = now();
        user.updatedAt = now();
        JwtService.TokenPair pair = jwt.issue(user.id);
        user.refreshTokenHash = pair.refreshHash();
        return ApiResponse.ok("access_token", pair.accessToken(), "refresh_token", pair.refreshToken(),
                "role", user.role, "nickname", user.nickname);
    }

    @Transactional
    public Map<String, Object> refresh(String rawToken) {
        JwtService.ParsedToken token = jwt.parse(rawToken, "refresh");
        UserAccount user = users.lockById(token.userId()).orElseThrow(() -> new ApiException(ApiError.TOKEN));
        accountState(user);
        if (!JwtService.sameHash(user.refreshTokenHash, JwtService.hash(rawToken))) {
            throw new ApiException(ApiError.TOKEN);
        }
        JwtService.TokenPair pair = jwt.issue(user.id);
        user.refreshTokenHash = pair.refreshHash();
        user.updatedAt = now();
        return ApiResponse.ok("access_token", pair.accessToken(), "refresh_token", pair.refreshToken());
    }

    @Transactional(readOnly = true)
    public AuthenticatedUser authenticate(String rawToken) {
        JwtService.ParsedToken token = jwt.parse(rawToken, "access");
        UserAccount user = users.findById(token.userId()).orElseThrow(() -> new ApiException(ApiError.TOKEN));
        verifySession(user, token.sessionHash());
        return new AuthenticatedUser(user.id, user.role, token.sessionHash());
    }

    @Transactional
    public void logout(AuthenticatedUser principal) {
        UserAccount user = current(principal);
        user.refreshTokenHash = null;
        user.updatedAt = now();
    }

    @Transactional
    public Map<String, Object> me(AuthenticatedUser principal) {
        UserAccount user = current(principal);
        return ApiResponse.ok("login_id", user.loginId, "nickname", user.nickname,
                "save_history", "Y".equals(user.privacyAgreed),
                "created_at", user.createdAt.atOffset(ZoneOffset.ofHours(9)).toString());
    }

    @Transactional
    public void update(AuthenticatedUser principal, AuthRequests.Profile request) {
        UserAccount user = current(principal);
        if (request.nickname() != null) {
            nicknameRule(request.nickname());
            user.nickname = request.nickname();
        }
        if (request.saveHistory() != null) {
            String consent = request.saveHistory() ? "Y" : "N";
            if (!consent.equals(user.privacyAgreed)) {
                user.privacyAgreed = consent;
                user.agreedAt = now();
            }
        }
        user.updatedAt = now();
    }

    @Transactional
    public void changePassword(AuthenticatedUser principal, AuthRequests.Password request) {
        UserAccount user = current(principal);
        if (!passwords.matches(request.currentPassword(), user.passwordHash)) {
            throw new ApiException(ApiError.CURRENT_PASSWORD);
        }
        passwordRule(request.newPassword(), user.role);
        user.passwordHash = passwords.encode(request.newPassword());
        user.refreshTokenHash = null;
        user.updatedAt = now();
    }

    @Transactional
    public void withdraw(AuthenticatedUser principal, String password) {
        UserAccount user = current(principal);
        // Administrative/company references have no agreed withdrawal policy yet.
        if (!"USER".equals(user.role)) throw new ApiException(ApiError.FORBIDDEN);
        if (!passwords.matches(password, user.passwordHash)) throw new ApiException(ApiError.CURRENT_PASSWORD);
        cleanup.anonymize(user.id);
        user.status = "WITHDRAWN";
        user.passwordHash = passwords.encode(UUID.randomUUID().toString());
        user.nickname = "탈퇴회원";
        user.privacyAgreed = "N";
        user.agreedAt = now();
        user.refreshTokenHash = null;
        user.lastLoginAt = null;
        user.lockedUntil = null;
        user.loginFailCount = 0;
        user.updatedAt = now();
    }

    public record CurrentAccount(long userId, boolean saveHistory) {}

    // Consultation transactions share the account lock with consent changes, logout and withdrawal.
    @Transactional(propagation = Propagation.MANDATORY)
    public CurrentAccount lockCurrentAccount(AuthenticatedUser principal) {
        UserAccount user = current(principal);
        return new CurrentAccount(user.id, "Y".equals(user.privacyAgreed));
    }

    private UserAccount current(AuthenticatedUser principal) {
        UserAccount user = users.lockById(principal.userId()).orElseThrow(() -> new ApiException(ApiError.TOKEN));
        // Recheck after obtaining the row lock: the filter may have preceded token rotation/revocation.
        verifySession(user, principal.sessionHash());
        return user;
    }

    private void verifySession(UserAccount user, String sessionHash) {
        accountState(user);
        if (!JwtService.sameHash(user.refreshTokenHash, sessionHash)) throw new ApiException(ApiError.TOKEN);
    }

    private void accountState(UserAccount user) {
        if (!ROLES.contains(user.role) || (!"ACTIVE".equals(user.status) && !"LOCKED".equals(user.status))
                || ("LOCKED".equals(user.status) && user.lockedUntil == null)) {
            throw new ApiException(ApiError.INACTIVE);
        }
        if (user.lockedUntil != null && user.lockedUntil.isAfter(now())) throw new ApiException(ApiError.LOCKED);
    }

    private static void passwordRule(String password, String role) {
        int minimum = "ADMIN".equals(role) ? 10 : 8;
        int maximum = "ADMIN".equals(role) ? 72 : 20;
        if (password == null || password.length() < minimum || password.length() > maximum
                || !password.chars().allMatch(c -> c >= 33 && c <= 126)) {
            throw new ApiException(ApiError.PASSWORD_RULE);
        }
        int classes = (password.matches(".*[A-Za-z].*") ? 1 : 0)
                + (password.matches(".*[0-9].*") ? 1 : 0)
                + (password.matches(".*[^A-Za-z0-9].*") ? 1 : 0);
        if (classes < ("ADMIN".equals(role) ? 3 : 2)) throw new ApiException(ApiError.PASSWORD_RULE);
    }

    private static void nicknameRule(String nickname) {
        int length = nickname.codePointCount(0, nickname.length());
        if (nickname.isBlank() || length < 2 || length > 12) throw new ApiException(ApiError.INPUT);
    }

    private static LocalDateTime now() {
        return LocalDateTime.now(ZoneId.of("Asia/Seoul")).withNano(0);
    }
}
