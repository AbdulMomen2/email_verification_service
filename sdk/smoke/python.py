import os
from time import sleep

from oikko_verification import ApiClient, Configuration, JobsApi
from oikko_verification.exceptions import ApiException

settings = Configuration(
    host=os.environ["OIKKO_SDK_URL"], access_token=os.environ["OIKKO_SDK_TOKEN"], retries=0
)
with ApiClient(settings) as client:
    jobs = JobsApi(client)
    try:
        jobs.get_limits(_request_timeout=10)
    except ApiException as error:
        assert error.status == 503 and error.headers.get("Retry-After") == "1"
        sleep(int(error.headers["Retry-After"]))
    else:
        raise AssertionError("Expected the fixture to throttle the initial request")
    assert jobs.get_limits(_request_timeout=10).max_bulk_rows == 1_000_000
