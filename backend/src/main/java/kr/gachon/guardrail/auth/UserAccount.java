package kr.gachon.guardrail.auth;

import jakarta.persistence.Column;
import jakarta.persistence.Entity;
import jakarta.persistence.GeneratedValue;
import jakarta.persistence.GenerationType;
import jakarta.persistence.Id;
import jakarta.persistence.Table;
import java.time.LocalDateTime;
import org.hibernate.annotations.JdbcTypeCode;
import org.hibernate.type.SqlTypes;

@Entity
@Table(name = "USERS")
public class UserAccount {
    @Id @GeneratedValue(strategy = GenerationType.IDENTITY)
    @Column(name = "USER_ID", nullable = false)
    Long id;
    @Column(name = "LOGIN_ID", nullable = false, length = 50, unique = true)
    String loginId;
    @Column(name = "PASSWORD_HASH", nullable = false, length = 100)
    String passwordHash;
    @Column(name = "NICKNAME", nullable = false, length = 30)
    String nickname;
    @Column(name = "ROLE", nullable = false, length = 10)
    String role;
    @Column(name = "TERMS_AGREED_AT", nullable = false, columnDefinition = "DATETIME")
    LocalDateTime termsAgreedAt;
    @Column(name = "PRIVACY_AGREED", nullable = false, columnDefinition = "CHAR(1)")
    @JdbcTypeCode(SqlTypes.CHAR)
    String privacyAgreed;
    @Column(name = "AGREED_AT", columnDefinition = "DATETIME")
    LocalDateTime agreedAt;
    @Column(name = "STATUS", nullable = false, length = 10)
    String status;
    @Column(name = "LOGIN_FAIL_COUNT", nullable = false)
    Byte loginFailCount;
    @Column(name = "LOCKED_UNTIL", columnDefinition = "DATETIME")
    LocalDateTime lockedUntil;
    @Column(name = "REFRESH_TOKEN_HASH", columnDefinition = "CHAR(64)")
    @JdbcTypeCode(SqlTypes.CHAR)
    String refreshTokenHash;
    @Column(name = "LAST_LOGIN_AT", columnDefinition = "DATETIME")
    LocalDateTime lastLoginAt;
    @Column(name = "CREATED_AT", nullable = false, columnDefinition = "DATETIME")
    LocalDateTime createdAt;
    @Column(name = "UPDATED_AT", nullable = false, columnDefinition = "DATETIME")
    LocalDateTime updatedAt;

    protected UserAccount() {}
}
