from core.dtos.baseDtos import BaseResponseDto


def ok(data=None, code=200, next_page=None):
    return BaseResponseDto(success=True, code=code, data=data, next_page=next_page)


def fail(code=500, message="boom"):
    return BaseResponseDto(success=False, code=code, data=None, message=message)
