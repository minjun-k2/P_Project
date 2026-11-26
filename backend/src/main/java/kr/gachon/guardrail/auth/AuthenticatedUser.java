package kr.gachon.guardrail.auth;

public record AuthenticatedUser(long userId, String role, String sessionHash) {}
