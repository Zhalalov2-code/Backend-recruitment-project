from fastapi import APIRouter
from typing import List
from ....schemas.country import CountryItem
from ....data.countries import OFFICIAL_COUNTRIES

router = APIRouter()

@router.get("", response_model=List[CountryItem])
def get_countries():
    """
    Возвращает официальный реестр 48 государств на трех языках (LT, EN, RU).
    """
    return OFFICIAL_COUNTRIES
