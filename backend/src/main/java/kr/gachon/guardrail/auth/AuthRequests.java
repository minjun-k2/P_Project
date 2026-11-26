package kr.gachon.guardrail.auth;

import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotNull;
import jakarta.validation.constraints.Pattern;
import jakarta.validation.constraints.Size;

public final class AuthRequests {
    private AuthRequests() {}

    public record Agreements(Boolean terms, Boolean sensitiveInfo, Boolean externalAi, Boolean notDiagnosis) {
        boolean accepted() {
            return Boolean.TRUE.equals(terms) && Boolean.TRUE.equals(sensitiveInfo)
                    && Boolean.TRUE.equals(externalAi) && Boolean.TRUE.equals(notDiagnosis);
        }
    }

    public record Signup(
            @NotNull @Pattern(regexp = "[A-Za-z0-9]{4,20}") String loginId,
            @NotNull String password, String nickname, Agreements agreements, Boolean saveHistory) {}

    public record Login(@NotBlank @Size(max = 50) String loginId,
                        @NotBlank @Size(max = 72) String password) {}
    public record Refresh(String refreshToken) {}
    public record Profile(String nickname, Boolean saveHistory) {}
    public record Password(@NotBlank @Size(max = 72) String currentPassword,
                           @NotNull String newPassword) {}
    public record Withdrawal(@NotBlank @Size(max = 72) String password) {}
}
