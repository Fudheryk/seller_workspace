import random

ANDROID_VERSIONS = [str(i) for i in range(4, 15)] + ["15.0", "16.0", "17.0", "18.0", "19.0", "20.0"]
IOS_VERSIONS = ["13.0", "14.0", "15.0", "16.0", "17.0", "18.0", "19.0", "20.0", "21.0", "22.0"]
CHROME_VERSIONS = [
    "90.0.4430.93",
    "91.0.4472.77",
    "92.0.4515.107",
    "93.0.4577.63",
    "94.0.4606.71",
    "95.0.4638.69",
    "96.0.4664.45",
    "97.0.4692.71",
    "98.0.4758.102",
    "99.0.4844.51",
    "100.0.4896.60",
    "101.0.4951.64",
    "102.0.5005.61",
    "103.0.5060.53",
    "104.0.5110.77",
    "105.0.5195.52",
    "106.0.5249.55",
    "107.0.5301.43",
    "108.0.5353.65",
    "109.0.5404.87",
]
SAFARI_VERSIONS = ["13.1", "14.0", "14.1", "15.0", "15.1", "15.2", "15.3", "15.4", "15.5", "15.6"]
FIREFOX_VERSIONS = [
    "78.0",
    "79.0",
    "80.0",
    "81.0",
    "82.0",
    "83.0",
    "84.0",
    "85.0",
    "86.0",
    "87.0",
    "88.0",
    "89.0",
    "90.0",
    "91.0",
    "92.0",
    "93.0",
    "94.0",
    "95.0",
    "96.0",
    "97.0",
    "98.0",
    "99.0",
    "100.0",
    "101.0",
    "102.0",
    "103.0",
    "104.0",
    "105.0",
    "106.0",
    "107.0",
    "108.0",
    "109.0",
]

ANDROID_MODELS = [
    "Pixel 5",
    "Pixel 4 XL",
    "Pixel 4a",
    "Pixel 3a",
    "Pixel 2 XL",
    "Pixel 3 XL",
    "Pixel 6",
    "Pixel 7",
    "Pixel 7 Pro",
    "Pixel 4",
    "Samsung Galaxy S21",
    "Samsung Galaxy S20",
    "Samsung Galaxy Note 20",
    "Samsung Galaxy A50",
    "Samsung Galaxy A51",
    "Samsung Galaxy A71",
    "Samsung Galaxy S10",
    "Samsung Galaxy S9",
    "Samsung Galaxy S8",
    "Samsung Galaxy S22",
]
IOS_MODELS = [
    "iPhone 12",
    "iPhone 12 Pro",
    "iPhone 12 Pro Max",
    "iPhone 11",
    "iPhone 11 Pro",
    "iPhone 11 Pro Max",
    "iPhone SE (2nd generation)",
    "iPhone XR",
    "iPhone XS",
    "iPhone XS Max",
    "iPhone X",
    "iPhone 13",
    "iPhone 13 Pro",
    "iPhone 13 Pro Max",
    "iPhone 14",
    "iPhone 14 Pro",
    "iPhone 14 Pro Max",
    "iPhone 14 Plus",
]
WINDOWS_VERSIONS = ["10.0", "10.1", "11.0"]
MACOS_VERSIONS = [
    "10_15_7",
    "11_0",
    "11_1",
    "11_2",
    "11_3",
    "11_4",
    "11_5",
    "11_6",
    "12_0",
    "12_1",
    "12_2",
    "12_3",
    "12_4",
    "12_5",
    "12_6",
    "13_0",
    "13_1",
    "13_2",
    "13_3",
    "13_4",
    "13_5",
    "13_6",
]

DESKTOP_BROWSERS = [
    (
        "Mozilla/5.0 (Windows NT {windows_version}; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/{chrome_version} Safari/537.36",
        WINDOWS_VERSIONS,
    ),
    (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X {macos_version}) "
        "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/{safari_version} Safari/605.1.15",
        MACOS_VERSIONS,
    ),
    (
        "Mozilla/5.0 (Windows NT {windows_version}; Win64; x64; rv:91.0) " "Gecko/20100101 Firefox/{firefox_version}",
        WINDOWS_VERSIONS,
    ),
    (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X {macos_version}; rv:91.0) " "Gecko/20100101 Firefox/{firefox_version}",
        MACOS_VERSIONS,
    ),
]

MOBILE_BROWSERS = [
    (
        "Mozilla/5.0 (Linux; Android {android_version}; {android_model}) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/{chrome_version} Mobile Safari/537.36",
        ANDROID_VERSIONS,
        ANDROID_MODELS,
    ),
    (
        "Mozilla/5.0 (iPhone; CPU iPhone OS {ios_version} like Mac OS X) "
        "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/{safari_version} Mobile/15E148 Safari/604.1",
        IOS_VERSIONS,
        IOS_MODELS,
    ),
    (
        "Mozilla/5.0 (iPhone; CPU iPhone OS {ios_version} like Mac OS X) "
        "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/{safari_version} Mobile/15E148 Safari/{safari_version}",
        IOS_VERSIONS,
        IOS_MODELS,
    ),
    (
        "Mozilla/5.0 (iPhone; CPU iPhone OS {ios_version} like Mac OS X) "
        "AppleWebKit/605.1.15 (KHTML, like Gecko) CriOS/{chrome_version} Mobile/15E148 Safari/604.1",
        IOS_VERSIONS,
        IOS_MODELS,
    ),
    (
        "Mozilla/5.0 (Android {android_version}; Mobile; rv:91.0) Gecko/91.0 Firefox/{firefox_version}",
        ANDROID_VERSIONS,
        ANDROID_MODELS,
    ),
    (
        "Mozilla/5.0 (iPhone; CPU iPhone OS {ios_version} like Mac OS X; rv:91.0) "
        "Gecko/91.0 Firefox/{firefox_version}",
        IOS_VERSIONS,
        IOS_MODELS,
    ),
]


def generate_user_agent(browse_desktop=False):
    browser_template, *versions_and_models = random.choice(DESKTOP_BROWSERS if browse_desktop else MOBILE_BROWSERS)
    versions_and_models = [random.choice(values) for values in versions_and_models]
    return browser_template.format(
        windows_version=versions_and_models[0] if "windows_version" in browser_template else "",
        macos_version=versions_and_models[0] if "macos_version" in browser_template else "",
        android_version=versions_and_models[0] if "android_version" in browser_template else "",
        ios_version=versions_and_models[0] if "ios_version" in browser_template else "",
        android_model=versions_and_models[1] if len(versions_and_models) > 1 else "",
        safari_version=random.choice(SAFARI_VERSIONS),
        chrome_version=random.choice(CHROME_VERSIONS),
        firefox_version=random.choice(FIREFOX_VERSIONS),
    )
