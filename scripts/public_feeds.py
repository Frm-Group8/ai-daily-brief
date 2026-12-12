"""Public subscription lists, pinned by publisher so a renamed feed cannot change owners silently.
https://wechat2rss.xlab.app/list/all
https://github.com/ginobefun/BestBlogs/blob/main/opml/bestblogs_wechat2rss_opml_all.opml
"""

XLAB = "https://wechat2rss.xlab.app/feed/"
BESTBLOGS = "https://wechat2rss.bestblogs.dev/feed/"

# Published in github.com/ginobefun/BestBlogs/blob/main/BestBlogs_RSS_Twitters.opml
X_FEEDS = {
    2: "https://api.xgo.ing/rss/user/e30d4cd223f44bed9d404807105c8927",
    3: "https://api.xgo.ing/rss/user/af19d054e26a49129f23abfa82d9e268",
    6: "https://api.xgo.ing/rss/user/4a884d5e2f3740c5a26c9c093de6388a",
}

WECHAT_FEEDS = {
    30: [XLAB + "eb4d04149424a874693a51c6fdda0dba8673f5e4.xml"],
    31: [BESTBLOGS + "d0767d885e6ba213344fb0c0408c51331e23a994.xml"],
    32: [XLAB + "c74ed6db00cfbf16f2a048a165b4453f982681f0.xml",
         BESTBLOGS + "39fc51b0b1316137e608c45da5dbbca4f9eb9538.xml"],
    34: [BESTBLOGS + "1709da4f538d4ce4fb6d7a8ba1a5a1c297919601.xml"],
    35: [BESTBLOGS + "433d2134dca54d80804daf32e8be546155be3300.xml"],
    36: [BESTBLOGS + "00306b171f754d463b28cf83f3ba086ad009b430.xml"],
    37: [BESTBLOGS + "26fef2307bebc8673703f7e726982d8f56c9a219.xml"],
    38: [XLAB + "ede30346413ea70dbef5d485ea5cbb95cca446e7.xml",
         BESTBLOGS + "e531a18b21c34cf787b83ab444eef659d7a980de.xml"],
    41: [BESTBLOGS + "6cc437d76f9dc4f7c35011c72e471e33e7bdd384.xml"],
    42: [BESTBLOGS + "b9a02e7d9e35178ef44fc560fcb5ec4995613af2.xml"],
    43: [XLAB + "7131b577c61365cb47e81000738c10d872685908.xml"],
    44: [XLAB + "9685937b45fe9c7a526dbc32e4f24ba879a65b9a.xml",
         BESTBLOGS + "1e0ac39f8952b2e7f0807313cf2633d25078a171.xml"],
    45: [XLAB + "4025ea55575daf8bfd8227e68b28d9638b073267.xml",
         BESTBLOGS + "d3a9e4d6f125cc98d1691dbc30cd97fec7ae2d03.xml"],
    46: [BESTBLOGS + "c5c43d4bc17bae656763859ed0903bb6314ec6fe.xml"],
}

WECHAT_PUBLISHERS = {
    30: "MjM5NjQ5MTI5OA==",
    31: "MzI5NzUyMzM1Mg==",
    32: "MzIzOTU0NTQ0MA==",
    34: "Mzk0OTYwNzc3NQ==",
    35: "MzkyMzI3NzQ0Mg==",
    36: "MzE5MTA3NzcxMQ==",
    37: "MzAxNDEwNjk5OQ==",
    38: "MzI3MTA0MTk1MA==",
    41: "Mzg5MjU0NTI5OQ==",
    42: "MzU1ODEzNjI2NA==",
    43: "MzIzNjc1NzUzMw==",
    44: "MjM5ODYwMjI2MA==",
    45: "MzI1MzYzMjE0MQ==",
    46: "MzcwMjM3ODEzOA==",
}
