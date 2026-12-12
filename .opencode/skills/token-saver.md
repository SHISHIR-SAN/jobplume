---
name: token-saver
description: Rules for minimal, efficient code generation
summary: Token-efficient coding practices
---

# Token Saver Rules

## Core Principles
1. **Library-first**: Use existing libraries before writing new code
2. **DRY**: Don't Repeat Yourself - reuse patterns
3. **Minimal**: Write only what's necessary
4. **Efficient**: Choose efficient algorithms and data structures

## Code Generation Rules

### Python
- Use list comprehensions over loops when appropriate
- Use `pathlib` over `os.path`
- Use `f-strings` over `.format()` or `%`
- Use `dataclasses` or `NamedTuple` for simple data structures
- Use `enum.Enum` for constants
- Use `typing` for type hints

### TypeScript/JavaScript
- Use `const` over `let` when possible
- Use arrow functions for callbacks
- Use template literals over string concatenation
- Use optional chaining `?.` and nullish coalescing `??`
- Use destructuring for object/array access

### Database
- Use connection pooling
- Batch INSERT/UPDATE operations
- Use raw SQL for complex queries
- Add proper indexes

### API Design
- Use REST conventions
- Paginate large responses
- Cache responses when possible
- Use HTTP status codes correctly

## File Organization
- Keep files under 500 lines
- Group related functionality
- Use clear, descriptive names
- Add type hints/annotations

## Documentation
- Write concise docstrings
- Use inline comments sparingly
- Keep README focused and brief

## Anti-Patterns to Avoid
- Don't over-engineer
- Don't add unnecessary abstractions
- Don't duplicate logic
- Don't ignore errors
- Don't hardcode values
