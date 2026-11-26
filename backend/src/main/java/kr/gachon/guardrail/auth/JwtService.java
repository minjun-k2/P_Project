package kr.gachon.guardrail.auth;

import io.jsonwebtoken.Claims;
import io.jsonwebtoken.JwtException;
import io.jsonwebtoken.JwtParser;
import io.jsonwebtoken.Jwts;
import io.jsonwebtoken.io.Decoders;
import io.jsonwebtoken.security.Keys;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.time.Duration;
import java.time.Instant;
import java.time.temporal.ChronoUnit;
import java.util.Date;
import java.util.HexFormat;
import java.util.UUID;
import javax.crypto.SecretKey;
import kr.gachon.guardrail.common.ApiError;
import kr.gachon.guardrail.common.ApiException;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Service;

@Service
public class JwtService {
    private final SecretKey key;
    private final JwtParser parser;
    private static final Duration ACCESS_TTL = Duration.ofMinutes(30);
    private static final Duration REFRESH_TTL = Duration.ofDays(14);

    public JwtService(@Value("${security.jwt.secret}") String secret) {
        try {
            key = Keys.hmacShaKeyFor(Decoders.BASE64.decode(secret));
        } catch (RuntimeException exception) {
            throw new IllegalStateException("JWT signing key must contain at least 32 random Base64-encoded bytes");
        }
        parser = Jwts.parser().verifyWith(key).requireIssuer("guardrail")
                .sig().clear().add(Jwts.SIG.HS256).and().build();
    }

    public record TokenPair(String accessToken, String refreshToken, String refreshHash) {}
    public record ParsedToken(long userId, String sessionHash) {}

    public TokenPair issue(long userId) {
        Instant now = Instant.now().truncatedTo(ChronoUnit.SECONDS);
        String refresh = Jwts.builder().issuer("guardrail").subject(Long.toString(userId))
                .claim("token_use", "refresh").id(UUID.randomUUID().toString())
                .issuedAt(Date.from(now)).expiration(Date.from(now.plus(REFRESH_TTL)))
                .signWith(key, Jwts.SIG.HS256).compact();
        String hash = hash(refresh);
        String access = Jwts.builder().issuer("guardrail").subject(Long.toString(userId))
                .claim("token_use", "access").claim("session_hash", hash)
                .id(UUID.randomUUID().toString()).issuedAt(Date.from(now))
                .expiration(Date.from(now.plus(ACCESS_TTL))).signWith(key, Jwts.SIG.HS256).compact();
        return new TokenPair(access, refresh, hash);
    }

    public ParsedToken parse(String token, String purpose) {
        try {
            if (token == null || token.length() > 4096) throw new ApiException(ApiError.TOKEN);
            Claims claims = parser.parseSignedClaims(token).getPayload();
            Duration ttl = "access".equals(purpose) ? ACCESS_TTL : REFRESH_TTL;
            Date issued = claims.getIssuedAt();
            Date expires = claims.getExpiration();
            if (!purpose.equals(claims.get("token_use", String.class)) || issued == null || expires == null
                    || claims.getId() == null || issued.toInstant().isAfter(Instant.now())
                    || !expires.after(issued) || expires.getTime() - issued.getTime() > ttl.toMillis()) {
                throw new ApiException(ApiError.TOKEN);
            }
            long id = Long.parseLong(claims.getSubject());
            String sessionHash = claims.get("session_hash", String.class);
            if (id <= 0 || ("access".equals(purpose)
                    && (sessionHash == null || !sessionHash.matches("[a-f0-9]{64}")))) {
                throw new ApiException(ApiError.TOKEN);
            }
            return new ParsedToken(id, sessionHash);
        } catch (JwtException | IllegalArgumentException exception) {
            throw new ApiException(ApiError.TOKEN);
        }
    }

    public static String hash(String token) {
        try {
            return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256")
                    .digest(token.getBytes(StandardCharsets.UTF_8)));
        } catch (NoSuchAlgorithmException exception) {
            throw new IllegalStateException("SHA-256 unavailable");
        }
    }

    public static boolean sameHash(String first, String second) {
        return first != null && second != null && MessageDigest.isEqual(
                first.getBytes(StandardCharsets.US_ASCII), second.getBytes(StandardCharsets.US_ASCII));
    }
}
