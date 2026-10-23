from pydantic import BaseModel

class CountryItem(BaseModel):
    id: int
    lt: str
    en: str
    ru: str
