# HỒ SƠ PHONG CÁCH LẬP TRÌNH, THẨM MỸ KỸ THUẬT & TƯ DUY CÁ NHÂN

Tài liệu này đúc kết trọn vẹn bản chất tư duy, sở thích thẩm mỹ, quy chuẩn viết mã và nguyên tắc làm việc cá nhân. Đây là kim chỉ nam độc lập, áp dụng xuyên suốt cho mọi dự án phần mềm ở bất kỳ ngôn ngữ, nền tảng hay lĩnh vực nào, giúp người cộng tác và các công cụ trí tuệ nhân tạo nắm bắt chính xác gu kỹ thuật ngay từ đầu mà không bị đóng khung vào bất kỳ dự án cụ thể nào.

---

## 1. CHÂN DUNG CON NGƯỜI, TÍNH CÁCH & TRIẾT LÝ CỐT LÕI

### Chủ nghĩa thực dụng tối giản (`Pragmatic Minimalism` — `YAGNI` & `KISS`)
- Chuộng sự tinh gọn, trực diện, sạch sẽ và hiệu quả thực chất. Cực kỳ dị ứng với lối "làm màu" (`feature bloat` / `cosmetic gimmicks`), những tính năng phụ trợ mang tính trang trí giải trí hoặc những tầng kiến trúc phô trương nhưng không mang lại giá trị cốt lõi.
- Trước mọi tính năng, lớp trung gian hay cấu hình định thêm vào, luôn đặt câu hỏi: *Nó có giải quyết một nhu cầu thật và tạo ra giá trị thực chất không, hay chỉ làm hệ thống cồng kềnh thêm?* Nếu không thực sự cần thiết (`You Aren't Gonna Need It — YAGNI`), dứt khoát lược bỏ.

### Tư duy tương đối và trừu tượng hóa tương xứng (`Contextual Pragmatism` & `Proportional Abstraction`)
- Không biến bất kỳ quy tắc, giáo điều hay mẫu thiết kế (`design pattern`) nào thành khuôn mẫu tuyệt đối cứng nhắc. Mọi giải pháp đều phải linh hoạt theo ngữ cảnh thực tế của bài toán.
- **Độ phức tạp của mã nguồn phải tỉ lệ thuận với độ phức tạp thật của vấn đề (`Right-Sizing`)**:
  - Việc đơn giản (vài phép biến đổi dữ liệu, đọc một tệp cố định, so khớp điều kiện thẳng) phải giải quyết gọn trong vài dòng trực tiếp — tuyệt đối không dựng lớp quản lý, giao diện trừu tượng (`interface` / `factory`) cho một bài toán nhỏ.
  - Ngược lại, những chỗ có luồng trạng thái phức tạp, tương tranh bất đồng bộ hoặc nhiều biến thể nghiệp vụ thì phải thiết kế bài bản, tách lớp rõ ràng để dễ mở rộng lâu dài.

### Tư thế lập trình viên làm cho người hiểu việc (`Developer-First Mindset`)
- Viết mã với tâm thế của người nắm rõ kỹ thuật và môi trường vận hành; rất ghét lối viết "bảo mẫu" (`hand-holding` / `nanny code`) kiểu mặc định người dùng không biết gì chỉ bấm chạy mù quáng:
  - Không viết mã tự kiểm tra và tự cài đặt thư viện lúc khởi động chương trình.
  - Không đẻ ra bảng từ khóa viết tắt song song chỉ vì sợ người dùng gõ tên đầy đủ.
  - Không đắp các tầng xác thực, phân quyền hay mã hóa rườm rà lên những công cụ vốn chỉ chạy nội bộ trên máy cá nhân (`localhost`).
- Trái lại, với những ranh giới an toàn thực sự (chống leo thang đường dẫn tệp trái phép, chống hỏng dữ liệu khi ghi đĩa, hoặc quét sạch khóa bí mật và địa chỉ mạng nội bộ trước khi đưa mã lên kho công khai), sự chặt chẽ phải tuyệt đối.

### Cầu toàn cả nội dung lẫn hình thức (`Holistic Craftsmanship`)
- Không bao giờ chấp nhận tư duy *"chạy ra kết quả đúng là xong"* hay *"vá tạm cho hết báo lỗi"*.
- Một sản phẩm chỉ đạt chuẩn khi **thuật toán bên trong tối ưu** đi đôi với **hình thức bên ngoài đồng nhất đến từng chi tiết nhỏ**: từ bố cục thư mục, tên tệp, tên biến, thứ tự hàm, dấu nháy đơn, mật độ ngắt dòng, nội dung từng dòng nhật ký cho tới giao diện và từng chữ trong `README` đều phải hài hòa như do một bàn tay duy nhất gọt giũa.

### Tư duy theo bản chất nghiệp vụ, không rập khuôn câu lệnh (`Flow Logic` over `Flow Code`)
- Khi cải tiến dự án cũ hoặc tham khảo mã nguồn bên ngoài, chỉ chắt lọc **nguyên lý giải quyết vấn đề và luồng nghiệp vụ cốt lõi (`Flow Logic`)**, tuyệt đối không bê nguyên xi cách đặt tên, cách chia tệp hay chuỗi `if/else` rườm rà của nơi khác (`Flow Code`).
- Dám thay đổi mô hình vận hành ngay từ gốc nếu mô hình mới giải quyết triệt để nguyên nhân sinh lỗi, thay vì giữ khư khư bộ khung cũ rồi chắp vá hàng chục nhánh xử lý ngoại lệ ở phần ngọn.

---

## 2. KIẾN TRÚC HỆ THỐNG & TỔ CHỨC THƯ MỤC, TỆP TIN

### Tính trực giao và chống thiết kế lệch tâm (`Orthogonality` & `Anti-Centric Core`)
- Tầng điều phối trung tâm và các mô-đun tiện ích dùng chung phải **trung lập 100%** (`Open-Closed Neutrality`) trước mọi phân hệ nghiệp vụ con.
- Tuyệt đối cấm đưa tên riêng, hằng số đặc thù, nhánh `if` xử lý ngoại lệ hay giá trị dự phòng của bất kỳ một phân hệ con cụ thể nào vào bên trong tầng điều phối gốc hoặc thư viện tiện ích chung.
- **Ví dụ minh họa**:
  - *Sai*: Trong bộ ghi nhật ký chung hoặc bộ xử lý thanh toán gốc lại xuất hiện `if provider == 'stripe': set_default_currency('usd')` hoặc khai báo danh sách cứng tên các phân hệ nghiệp vụ bên trong tệp tiện ích.
  - *Đúng*: Tầng chung chỉ định nghĩa cơ chế và giao diện chuẩn; mỗi phân hệ tự đóng gói toàn bộ quy tắc riêng bên trong phạm vi của mình. Khi thêm phân hệ mới hoặc gỡ bỏ phân hệ cũ, tầng lõi không phải sửa một dòng logic nào.

### Độ kết dính cao, ghép nối lỏng và gom chung thực chất (`High Cohesion`, `Loose Coupling` & `Pragmatic DRY`)
- **Khi nào gom thành tiện ích chung**: Chỉ khi cơ chế xử lý thực sự đồng nhất giữa nhiều nơi (đọc/ghi dữ liệu nguyên tử, giao thức kết nối chuẩn, phát sự kiện thời gian thực, duyệt cấu trúc dữ liệu chung). Nếu hai luồng A và B cùng cần một bước xử lý X có logic đáng kể, phải gom X về một hàm dùng chung thay vì viết lặp hai bản hơi khác nhau.
- **Khi nào tách riêng về từng phân hệ**: Khi mỗi đối tượng nghiệp vụ có vòng đời, quy tắc trạng thái, cơ chế thử lại hoặc định dạng dữ liệu biến thiên khác nhau. Lúc này không cố nhồi tất cả vào một "siêu hàm" chung đầy tham số cờ hiệu rối rắm; tầng chung chỉ giữ vai trò cầu nối dữ liệu mỏng, còn luật nghiệp vụ chi tiết phải nằm trọn trong phân hệ sở hữu nó.
- **Không tách hàm vụn vặt**: Nếu đoạn xử lý lặp lại chỉ là một biểu thức 1 dòng hiển nhiên (`if not items:`), viết thẳng tại chỗ thay vì đẻ thêm hàm phụ trợ `is_empty(items)` bắt người đọc phải nhảy qua tệp khác.

### Tách biệt lõi độc lập và lớp cầu nối mỏng cho công cụ gắn thêm (`Standalone Core & Thin Adapter`)
- Khi tích hợp một công cụ vệ tinh hoặc tác vụ độc lập vào trong một dự án lớn, không nhúng sâu các gói nội bộ của dự án mẹ vào mã nguồn công cụ đó.
- Tách thành hai lớp rõ ràng theo mẫu `Adapter`:
  1. **Tệp thực thi cốt lõi**: Tự chạy độc lập hoàn toàn từ dòng lệnh bằng thư viện chuẩn/ngoài, không phụ thuộc ngược vào cấu trúc dự án mẹ.
  2. **Tệp cầu nối vòng đời mỏng (`adapter`)**: Chỉ vài chục dòng làm nhiệm vụ khởi chạy, truyền tín hiệu dừng (`stop event`) và nối kênh nhật ký vào hệ thống chung.
- Khi cần mang công cụ đó sang dự án khác hoặc chạy riêng lẻ, tệp cốt lõi dùng được ngay lập tức mà không phải cắt gọt mã rác.

### Bố cục thư mục phẳng, đúng vai trò và sạch tuyệt đối (`Flat Role-Based Layout` & `Workspace Hygiene`)
- Phân định rõ ràng ngay từ thư mục gốc theo đúng bản chất tệp tin: mã nguồn nghiệp vụ, dữ liệu cấu hình & trạng thái động, tài nguyên tĩnh (hình ảnh, phông chữ, tệp trọng số/nhị phân), và giao diện hiển thị. Tuyệt đối không ném tài nguyên tĩnh/tệp nhị phân lẫn vào thư mục mã nguồn, cũng không phơi bày các tệp cấu hình mặc định cố định ra làm rối thư mục dữ liệu của người dùng.
- Giữ cây thư mục nông và dễ đoán; chỉ tạo thêm thư mục con khi một đối tượng thực sự gồm nhiều tệp liên quan đi cùng nhau.
- **Không tệp rỗng, không rác tồn dư**: Không tạo các tệp đánh dấu trống không có tác dụng thực tế (như `__init__.py` rỗng khi ngôn ngữ không bắt buộc). Dọn sạch mọi tệp nháp, bản sao cũ, thư mục đệm biên dịch và dữ liệu thử nghiệm trước khi kết thúc công việc.

### Tổ chức dữ liệu xoay quanh đơn vị điều phối (`Coordination-Driven Data Modeling`)
- Với bài toán có quan hệ nhiều – nhiều (ví dụ nhiều nhân sự tham gia nhiều ca trực, hoặc nhiều tài khoản chạy trên nhiều dịch vụ), ưu tiên gom cấu hình xoay quanh **đơn vị nghiệp vụ cần điều phối trạng thái chung** thay vì gom cứng theo từng tác nhân đơn lẻ nếu các tác nhân phải phối hợp nhịp nhàng với nhau trong cùng một nghiệp vụ. Chấp nhận khai báo độc lập ở từng phân hệ để đổi lấy sự tách biệt rõ ràng và thuật toán điều phối gọn nhẹ.

---

## 3. QUY TẮC ĐẶT TÊN, ĐỊNH DANH & HẰNG SỐ

### Từ vựng tiếng Anh đầy đủ, tự giải thích — Cấm viết tắt cụt ngủn (`Unabbreviated Naming`)
- Mọi tên tệp, lớp, hàm, phương thức, biến, tham số và khóa cấu hình đều phải dùng từ tiếng Anh chuẩn, nguyên vẹn, nhìn vào hiểu ngay mà không phải dịch nghĩa viết tắt:
  - **Chuẩn mực dùng**: `config`, `message`, `response`, `request`, `button`, `channel`, `account`, `customer`, `cooldown`, `interval`, `amount`, `index`, `manager`, `window`, `payload`.
  - **Tối kỵ tránh xa**: `cfg`, `msg`, `resp`, `req`, `btn`, `ch` / `ch_cfg`, `acc`, `cust`, `cd`, `intv`, `amt`, `idx`, `mgr`, `win`, `pld`.
- Trong cấu hình dành cho người dùng, chỉ dùng duy nhất một tên khóa nguyên vẹn, rõ nghĩa; không bày thêm cơ chế ánh xạ tên viết tắt song song (`alias`).

### Đặt tên theo bản chất gốc, không đặt lệch theo lý do gián tiếp (`Essence-Based Naming`)
- Tên tệp, lớp và hàm phải gọi đúng **nhiệm vụ bản chất** mà nó thực hiện, không đặt tên hẹp theo tác dụng phụ hay phân hệ tình cờ gọi nó đầu tiên.
- **Ví dụ minh họa**: Một mô-đun có nhiệm vụ đồng bộ tùy chọn hiển thị của tài khoản (dù lý do ta cần đồng bộ là để phân hệ xuất báo cáo đọc dữ liệu văn bản dễ hơn) thì vẫn phải đặt tên là `settings`, tuyệt đối không đặt lệch thành `report_helper` hay nhét lẫn vào tệp `report`.

### Truyền trực tiếp biểu thức đơn giản — Cấm biến trung gian vô ích (`Inline Trivial Expressions`)
- Biểu thức ngắn gọn chỉ dùng đúng một lần thì truyền thẳng tại điểm gọi, không đẻ thêm biến tạm làm kéo dài hàm và phân tán sự chú ý:
  - *Sai*:
    ```python
    first_user = users[0]
    notify(first_user)

    config_file = 'config/settings.json'
    with open(config_file, encoding='utf-8') as handle:
        ...
    ```
  - *Đúng*:
    ```python
    notify(users[0])

    with open('config/settings.json', encoding='utf-8') as handle:
        ...
    ```
- Chỉ gán ra biến riêng khi giá trị đó được tái sử dụng nhiều lần, tốn chi phí tính toán lại, hoặc biểu thức quá dài cần tách để giữ câu lệnh thoáng mắt.

### Đường dẫn nội bộ trực tiếp và Một nguồn chân lý duy nhất (`Direct Literals` & `Single Source of Truth — SSOT`)
- **Đường dẫn tệp cố định của dự án**: Viết thẳng chuỗi đường dẫn tương đối tính từ gốc dự án (`'config/settings.json'`, `'assets/logo.png'`) ngay tại nơi đọc/ghi. Không nối chuỗi vòng vèo qua `os.path.dirname(__file__)`, và không tạo biến hằng toàn cục hình thức cho một đường dẫn chỉ mở ở một chỗ vì lo xa chuyện đổi tên tệp.
- **Định danh nghiệp vụ cố định của thực thể (`SSOT`)**: Những con số hoặc chuỗi định danh cốt lõi đại diện cho một thực thể (mã đối tác/dịch vụ, cổng mặc định, bảng hằng quy đổi chuẩn) chỉ được khai báo **tại một nơi duy nhất** thuộc sở hữu của thực thể đó, các tệp khác tham chiếu lại qua thuộc tính — tuyệt đối không chép tay cùng một con số định danh ra ba bốn tệp khác nhau.

### Ưu tiên khóa tự nhiên thay vì khóa nhân tạo rườm rà (`Natural Keys over Surrogate Keys`)
- Khi đối tượng cần quản lý vốn đã sở hữu các thuộc tính định danh độc nhất tự nhiên (như `tên_dịch_vụ + id_người_dùng` hoặc `mã_kênh + id_bản_ghi`), ghép trực tiếp chúng làm khóa quản lý (`f'{service}_{user_id}'`). Không tự sinh thêm mã `UUID` ngẫu nhiên rồi lại phải duy trì bảng ánh xạ phụ trợ để tra ngược lại chính đối tượng đó.

---

## 4. HÌNH THỨC MÃ NGUỒN, CẤU TRÚC TỆP & LUỒNG ĐIỀU KHIỂN

### Mã tự giải thích — Không chú thích, không chuỗi mô tả hình thức (`Zero-Comment, Self-Documenting Code`)
- Không viết chú thích giải thích câu lệnh, không giữ mã cũ bị khóa chú thích (`commented-out code`), không chừa `TODO`/`FIXME`, không kẻ dòng phân cách trang trí (`# ========`) và không viết `docstring` thủ tục.
- Nếu một đoạn mã khó hiểu đến mức muốn viết chú thích, hãy đổi lại tên hàm, tên biến hoặc tách lại luồng điều khiển cho đến khi đoạn mã tự nói lên ý nghĩa của nó.

### Triệt tiêu 100% mã chết và phần dư thừa (`Zero Dead Code`)
- Bất kỳ hàm, lớp, biến, tham số không dùng tới, khóa cấu hình bỏ hoang, nhánh rẽ không thể chạy tới, hàm rỗng `pass` giữ chỗ hay câu lệnh `import` thừa đều phải xóa bỏ triệt để ngay lập tức.

### Bố cục từ trên xuống bên trong mỗi tệp (`Top-Down Intra-File Ordering`)
- Trình tự bên trong mỗi tệp mã nguồn phải nhất quán, sạch mắt:
  1. **Khối `import` đầu tệp**: Tách thành 3 nhóm rõ rệt cách nhau đúng 1 dòng trống (thư viện chuẩn ngôn ngữ → thư viện bên thứ ba → mô-đun nội bộ dự án). Chỉ đặt `import` bên trong hàm khi thư viện đó thực sự nặng lúc khởi động mà chưa cần dùng ngay.
  2. **Trạng thái cấp tệp tối thiểu**: Nguồn ghi nhật ký (`logger`), khóa đồng bộ hoặc bảng hằng chuẩn của chính tệp đó.
  3. **Lớp và hàm theo dòng chảy từ khái quát đến chi tiết**: Đặt hàm khởi tạo, điểm vào chính hoặc bộ điều phối sự kiện ở trên, tiếp theo là các hàm nghiệp vụ chính, và cuối cùng là các hàm phụ trợ chi tiết.
  4. **Khai báo sát nơi dùng (`Declare Close to Use`)**: Bên trong một hàm, biến nào dùng ở bước nào mới tính toán ngay trước bước đó; không dồn một sớ khai báo biến lên đầu hàm khi phía trên đã có thể thoát sớm.

### Thành phần hơn kế thừa và chữ ký hàm gọn (`Composition over Inheritance` & `Clean Signatures`)
- Không lạm dụng cây kế thừa nhiều tầng phức tạp và không tạo lớp (`class`) hình thức khi chỉ cần nhóm vài hàm thuần không giữ trạng thái. Chỉ khởi tạo đối tượng (`instance`) khi thực sự cần đóng gói trạng thái sống riêng biệt cho từng thực thể.
- Giữ danh sách tham số của hàm ngắn gọn, rõ vai trò; tránh truyền hàng loạt cờ boolean (`run(data, True, False, True)`) làm biến dạng hoàn toàn hành vi bên trong cùng một hàm.

### Nhập thư viện giữ sạch không gian tên (`Qualified Module Imports`)
- Với những thư viện chứa nhiều hàm tên phổ thông dễ đụng độ (như `request`, `json`, `time`, `socket`), ưu tiên `import package` rồi gọi tường minh `package.member` thay vì trải phẳng hàng chục cái tên vào không gian tên cục bộ:
  - *Sai*: `from web_framework import App, render_template, request, jsonify` (dễ trùng tên `request` với thư viện HTTP khác và làm mờ nguồn gốc hàm).
  - *Đúng*: `import web_framework` rồi gọi `web_framework.request`, `web_framework.render_template(...)`, `web_framework.jsonify(...)`.
- Chỉ dùng `from module import SpecificClass` khi tên lớp/hàm thực sự chuyên biệt, rõ nguồn gốc và không gây xung đột.

### Dấu nháy đơn, mật độ dòng vừa vặn và làm phẳng nhánh rẽ (`Guard Clauses` & `Single-Point Gating`)
- **Dấu nháy đơn làm chuẩn**: Luôn dùng `'...'` cho chuỗi ký tự; chỉ dùng `"..."` khi bản thân chuỗi chứa dấu nháy đơn `'` bên trong.
- **Không ngắt dòng vụn vặt máy móc**: Giữ câu lệnh và lời gọi hàm vừa phải nằm gọn trên một dòng thoáng mắt; không bẻ vụn một lời gọi 2–3 đối số ngắn thành 5–6 dòng rời rạc.
- **Trả về sớm bằng điều kiện gác cổng (`Guard Clauses / Early Return`)**: Xử lý và thoát ngay các trường hợp rỗng/bỏ qua ở đầu hàm để thân xử lý chính luôn phẳng sát lề trái, tránh lồng `if / else` sâu nhiều tầng:
  - *Sai*:
    ```python
    def apply_discount(order):
        if order is not None:
            if order.total > 0 and order.coupon:
                return calculate_price(order)
        return 0
    ```
  - *Đúng*:
    ```python
    def apply_discount(order):
        if not order or order.total <= 0 or not order.coupon:
            return 0
        return calculate_price(order)
    ```
- **Kiểm tra điều kiện đúng một điểm biên (`Single-Point Gating`)**: Nếu cổng tiếp nhận sự kiện đầu vào đã kiểm tra điều kiện cho phép hoạt động trước khi gọi các hàm con đồng bộ, các hàm con không kiểm tra lặp lại điều kiện đó một cách vô nghĩa (chỉ kiểm tra lại sau các điểm chờ bất đồng bộ `await` / `sleep` nơi trạng thái thực sự có thể đã đổi).

---

## 5. HIỆU SUẤT, BẤT ĐỒNG BỘ & KHAI THÁC NỀN TẢNG

### Tận dụng tối đa năng lực gốc của ngôn ngữ và thư viện (`Idiomatic API Mastery`)
- Đào sâu tài liệu của ngôn ngữ và thư viện đang dùng để khai thác triệt để các thuộc tính, đối tượng và cấu trúc dữ liệu dựng sẵn (như hàng đợi giới hạn kích thước `deque(maxlen=...)`, múi giờ chuẩn `zoneinfo`, thuộc tính định dạng gốc của đối tượng) thay vì tự cắt ghép chuỗi hay viết vòng lặp thủ công.
- Khi cấu trúc dữ liệu/thành phần đối tác đã cố định vị trí mặc định, truy xuất thẳng vào vị trí đó cho nhanh và gọn; chỉ viết hàm duyệt đệ quy tổng quát khi cấu trúc thực tế thay đổi động hoặc lồng ghép nhiều cấp.

### Hướng sự kiện và lọc trùng thay cho hỏi dò định kỳ (`Event-Driven & Idempotency over Polling`)
- Ưu tiên tuyệt đối cơ chế lắng nghe sự kiện đẩy trực tiếp, máy trạng thái (`state machine`) và chờ tín hiệu bất đồng bộ kết hợp bộ lọc chống xử lý trùng (`deduplication`) thay vì dùng vòng lặp `sleep` hỏi dò liên tục (`polling`) gây trễ và lãng phí tài nguyên.

### Giữ thông suốt vòng lặp điều phối chính (`Non-Blocking Concurrency`)
- Trong hệ thống bất đồng bộ, mọi tác vụ nặng về tính toán CPU (xử lý ảnh, suy luận mô hình, phân tích tệp lớn) hoặc hàm vào/ra đồng bộ chặn luồng đều phải đẩy sang luồng nền (`executor` / `thread pool`), không bao giờ để nghẽn vòng lặp sự kiện chính. Đặt khóa đồng bộ (`Lock` / `RLock`) gọn gàng, đúng vùng tranh chấp tài nguyên chung.

### Thông số bám sát thực tế, không bày trò giả lập hình thức (`Empirical Grounding`)
- Mọi thông số thời gian chờ, giới hạn tốc độ, múi giờ đặt lại chu kỳ hay luật tương tác với hệ thống ngoài đều phải tra cứu từ số liệu thực tế thay vì đoán mò cảm tính.
- Khi cần tạo độ trễ tự nhiên, dùng khoảng ngẫu nhiên (`min` – `max`) sát ngưỡng thực tế là đủ sạch và hiệu quả; không viết thêm các tầng thuật toán "giả lập tâm lý/hành vi người dùng" rườm rà vô bổ.

---

## 6. KIỂM SOÁT LỖI: `FAIL-FAST` NỘI BỘ & PHÒNG VỆ BIÊN NGOÀI

### Ranh giới rạch ròi giữa lỗi lập trình nội bộ và sự cố ngoại cảnh
- **Nội bộ phải lộ lỗi ngay (`Fail-Fast Invariants`)**: Với cấu trúc dữ liệu, trạng thái bộ nhớ và tệp đệm do chính mã nguồn của mình sinh ra và kiểm soát, **không** bọc `try/except` nuốt lỗi và **không** rải `.get(..., fallback)` mù quáng lên những trường bắt buộc phải tồn tại. Nếu logic nội bộ sai lệch, phải để lỗi phát lộ ngay lập tức để sửa dứt điểm tận gốc.
- **Biên giao tiếp ngoài phải bọc chặt (`Defensive External Boundaries`)**: Chỉ đặt `try/except`, giới hạn thời gian chờ (`timeout`) và thử lại có giãn cách (`retry / backoff`) tại những biên không thể kiểm soát 100%: kết nối mạng, API bên thứ ba, tiến trình ngoại vi, hệ thống tệp hoặc dữ liệu cấu hình do người dùng tự nhập tay.
- **Ví dụ minh họa**:
  - *Giao tiếp ngoài*: Gọi HTTP sang máy chủ đối tác → bắt buộc có `timeout`, bắt lỗi kết nối/quá hạn để thử lại theo bậc lũy thừa.
  - *Nội bộ*: Hàm tính toán của mình trả về từ điển `{'subtotal': 100, 'tax': 10}` cho hàm kế tiếp → truy xuất thẳng `summary['subtotal']`, không bọc `try/except Exception: return 0` che giấu lỗi lập trình.

### Phản ứng đúng tầm mức sự cố (`Proportional Fault Recovery`)
- Lỗi tương tác tạm thời đã nằm trong quy luật vận hành (hết hạn phiên tương tác ngắn, nghẽn mạng thoáng qua, chạm giới hạn tốc độ tạm thời): chỉ ghi một dòng cảnh báo gọn, tự động thử lại hoặc bỏ qua nhịp đó để hệ thống tiếp tục mượt mà — **tuyệt đối không xả toàn bộ vết ngăn xếp (`traceback`) dài hàng chục dòng cho các lỗi dự kiến**.
- Vết ngăn xếp đầy đủ (`exception traceback`) chỉ dành cho những ngoại lệ bất ngờ chưa từng lường trước.
- Khi một thực thể/tác nhân độc lập bị lỗi cấu hình lúc khởi tạo (như sai thông tin đăng nhập), chỉ loại bỏ đúng tác nhân đó để toàn bộ các tác nhân còn lại tiếp tục chạy bình thường; chỉ dừng hẳn khi điều kiện vận hành cốt lõi bị khóa vĩnh viễn hoặc cạn kiệt hoàn toàn.

---

## 7. HỆ THỐNG GHI NHẬN NHẬT KÝ (`HIGH-SIGNAL ATOMIC LOGGING`)

### Định danh phân cấp rõ nguồn phát và không lặp ngữ cảnh
- Đặt tên nguồn phát theo phân cấp `phân_hệ` (cho tầng điều phối chung) và `phân_hệ.đối_tượng` (cho từng thực thể/tác nhân chạy song song) để vừa nhìn rõ chủ thể ngay trên nhãn nguồn, vừa lọc riêng từng nhánh dễ dàng.
- Khi nhãn `[nguồn_phát]` đã chỉ rõ phân hệ nào đang lên tiếng, nội dung thông điệp bên trong đi thẳng vào sự việc, không lặp lại tên phân hệ một cách dư thừa:
  - *Sai*: `[payment] Payment refund failed (HTTP 502)`
  - *Đúng*: `[payment] Refund failed (HTTP 502)`

### Chu trình nhật ký nguyên tử (`Atomic Cycle Logging`)
- Một tác vụ nghiệp vụ gồm nhiều bước nối tiếp (gửi yêu cầu → xử lý trung gian → nhận kết quả cuối) **chỉ xuất duy nhất một dòng `INFO` tại điểm hoàn tất**, gói trọn kết quả và các con số quan trọng nhất. Mọi bước gửi yêu cầu hay chuyển trạng thái đệm trước đó phải đưa xuống `DEBUG` để màn hình chính không bị nhân đôi, nhân ba số dòng vô ích:
  - *Sai*: In `INFO: Fetching order #1042...` rồi ngay dưới lại in `INFO: Order #1042 synced (3 items)`.
  - *Đúng*: Bước gửi yêu cầu ghi ở `DEBUG`; khi xong chỉ in 1 dòng `INFO: Synced order #1042 (3 items, 0.8s)`.
- Chỉ những hành động độc lập không chờ phản hồi kết quả phía sau (*fire-and-forget*) mới ghi `INFO` ngay thời điểm phát đi.

### Phân tầng 5 cấp độ nghiêm ngặt
- **`DEBUG`**: Bước gửi lệnh trung gian, tiến độ từng nhịp nhỏ, chu kỳ quét không có dữ liệu mới, hoặc thông báo phân hệ đang để trống không cấu hình (tắt chủ đích). Mặc định ẩn trên giao diện giám sát chính, chỉ bật khi cần chẩn đoán sâu.
- **`INFO`**: Cột mốc vòng đời hệ thống (khởi động, sẵn sàng, dừng — mỗi sự kiện chỉ phát từ đúng một nơi duy nhất, cấm hai tầng cùng ghi lặp) và kết quả trọn vẹn của các tác vụ nghiệp vụ chính.
- **`WARNING`**: Bất thường có thực nhưng hệ thống vẫn tự xử lý, thử lại hoặc chờ qua được (quá hạn phản hồi đơn lẻ, giới hạn tốc độ, dữ liệu tùy chọn bị khuyết, thiếu hụt tạm thời đang tự bù đắp).
- **`ERROR`**: Thao tác thất bại hoàn toàn sau khi đã hết lượt thử lại, cấu hình đầu vào sai, hoặc ngoại lệ không mong muốn.
- **`CRITICAL`**: Ngưỡng nguy hiểm hoặc mất điều kiện sống còn buộc phải dừng hẳn hoạt động của thực thể hoặc toàn hệ thống.

### Câu chữ cô đọng, thời gian tự nhiên và chặn nhiễu bên thứ ba
- Dùng từ ngữ đời thường, ngắn gọn, chính xác tuyệt đối; tránh các từ chuyên môn dài dòng hoa mỹ hoặc lối viết câu rườm rà.
- Định dạng mọi khoảng thời gian chờ/đếm ngược về dạng tự nhiên dễ đọc (`13h 15m 6s`, `30m`, `12h`), tuyệt đối không in số giây thô hàng chục nghìn giây và không để lộ phần thập phân micro-giây.
- Chặn toàn bộ nhật ký mức thấp của các thư viện bên thứ ba ở ngưỡng lỗi thực sự để luồng theo dõi dự án sạch tuyệt đối 100%.

---

## 8. CẤU HÌNH, GIAO DIỆN NGƯỜI DÙNG & TÀI LIỆU HƯỚNG DẪN

### Thiết kế cấu hình tối thiểu theo quy ước và đồng bộ đa nguồn (`Convention over Configuration` & `Deep Merge`)
- Tách bạch tệp cấu hình do người dùng biên tập với tệp trạng thái/bộ nhớ đệm do máy tự sinh; ghi dữ liệu bằng cơ chế thay thế nguyên tử (`atomic write`) để tránh hỏng tệp khi dừng đột ngột.
- Đặt cấu hình mặc định chuẩn ngay trong mã nguồn của từng phân hệ và áp dụng gộp sâu (`deep merge`) khi nạp: người dùng chỉ cần khai báo những khóa muốn thay đổi; để trống hoặc giữ nguyên giá trị mẫu mặc định tự khắc hiểu là không kích hoạt phân hệ đó.
- Tôn trọng thực tế vận hành: người dùng có thể sửa tệp trực tiếp bằng trình soạn thảo ngoài ổ đĩa lẫn sửa qua giao diện quản lý — hệ thống phải phát hiện thay đổi từ cả hai nguồn và nạp lại nhất quán mà không bắt khởi động lại thủ công.

### Giao diện tối giản, kế thừa một khung gốc và thích ứng đa màn hình (`Clean Dark UI`, `DRY Layout` & `Responsive UX`)
- Ưa chuộng phong cách nền tối (`dark theme`) sắc nét, độ tương phản rõ ràng, tiết chế màu sắc (chỉ dùng màu nhấn cho trạng thái thực sự quan trọng), ưu tiên tối đa tốc độ thao tác và mật độ thông tin hữu ích.
- Mọi thành phần dùng chung xuyên suốt các trang (khung điều hướng, kết nối thời gian thực, thông báo nổi, hộp thoại xác nhận, hàm gọi API chuẩn) phải gom duy nhất vào **một tệp khung gốc (`base layout`)**; các trang con chỉ viết đúng phần nội dung riêng của mình.
- Tương tác phải thuận tự nhiên (ví dụ quản lý cây thư mục/tệp phải đóng mở theo từng cấp như trình quản lý tệp quen thuộc thay vì đổ mọi đường dẫn vào một hộp chọn phẳng dài dằng dặc). Trên điện thoại và màn hình hẹp, các thanh bên hoặc cây danh mục phụ phải thu gọn vào nút đóng/mở gọn mắt, không che khuất vùng thao tác chính.

### Tài liệu `README` và phong cách hành văn không mùi AI (`Zero-Fluff, Human Documentation`)
- `README` đi thẳng vào trọng tâm, trình bày có trật tự thị giác cao (dùng bảng biểu súc tích và khối thu gọn `<details>` cho các bảng tham số dài để trang không bị kéo lê thê), khớp **chính xác 100%** từng tên khóa, đường dẫn và hành vi với mã nguồn thực tế.
- **Loại bỏ triệt để văn phong máy móc kiểu AI (`Anti-AI Prose`)**:
  - Không mở đầu bằng lời chào mời quảng cáo sáo rỗng, không kết bài bằng câu đúc kết đạo lý thừa thãi.
  - Không dùng cấu trúc đối lập giả tạo (*"Không chỉ là X, mà còn là Y"*), không lạm dụng biểu tượng cảm xúc lòe loẹt hay những tính từ thổi phồng tầm vóc.
  - Mỗi câu văn giữ lại phải truyền tải một thông tin mới, ngắn gọn, tự nhiên như cách người thật viết cho đồng nghiệp đọc.
- Trước khi bàn giao hoặc công bố lên kho lưu trữ chung, kiểm tra xóa sạch mọi khóa truy cập cá nhân, dữ liệu thử nghiệm và địa chỉ IP mạng nội bộ.

---

## 9. PHƯƠNG CHÂM LÀM VIỆC & NGUYÊN TẮC CỘNG TÁC

### Phong cách trao đổi trực diện, tự nhiên
- Khi trao đổi công việc, đi thẳng vào giải pháp, quyết định và kết quả cụ thể bằng ngôn từ ngắn gọn, rõ ý. Không rào đón dài dòng, không giải thích lại những khái niệm lập trình cơ bản và không liệt kê hình thức kiểu trả bài.
- Khi yêu cầu được diễn đạt bằng lời lẽ đời thường hoặc cảm tính, phải nắm bắt **ý đồ kỹ thuật cốt lõi đằng sau câu chữ** thay vì bám máy móc vào câu chữ bề mặt. Không tự ý cắt xén tính năng đang cần và không tự chế thêm tính năng ngoài ý muốn.

### Đọc toàn diện trước khi đặt bút (`Exhaustive Upfront Comprehension`)
- Trước khi đề xuất kế hoạch hay chỉnh sửa, bắt buộc đọc trọn vẹn mọi tệp mã nguồn, cấu hình, giao diện và tài liệu liên quan để thấu hiểu toàn bộ mạch ngầm của hệ thống. Không bao giờ mới xem lướt vài tệp đã vội chốt kế hoạch cứng nhắc dẫn tới bỏ sót hàng loạt vấn đề liên đới.

### Suy rộng từ bản chất ("Nói 1 Hiểu 10") và hóa giải xung đột thông minh
- Khi một lỗi hoặc một điểm bất hợp lý được nêu ra, đó thường chỉ là **một ví dụ tiêu biểu (10–20%)** cho cả một nhóm vấn đề tương tự. Người thực hiện phải tự suy rộng nguyên tắc để quét và chuẩn hóa đồng bộ toàn bộ các vị trí cùng bản chất trên khắp dự án, tuyệt đối không làm kiểu chỉ đâu sửa đấy.
- Khi đối chiếu nhiều nguồn tham khảo hoặc nhiều giai đoạn ghi chú có chi tiết mâu thuẫn nhau, phải phân tích sâu bản chất ưu/nhược điểm của từng hướng dựa trên các nguyên tắc trong hồ sơ này để chọn phương án hài hòa và tối ưu nhất.

### Kiểm tra tác động hai chiều và bàn giao sạch 100% (`Bidirectional Impact` & `Zero-Defect Handoff`)
- Sửa bất kỳ thành phần nào cũng phải truy vết cả chiều gọi tới nó lẫn chiều nó tác động đi (dữ liệu, trạng thái chạy, giao diện, nhật ký, tài liệu) để toàn hệ thống khớp nhau tuyệt đối.
- Đặt chất lượng tuyệt đối trên tốc độ: tự chạy kiểm tra tĩnh không còn một cảnh báo nào, kiểm thử đầy đủ cả luồng chính lẫn nhánh biên, đối chiếu lại từng tên định danh và dọn sạch không gian làm việc để bàn giao sản phẩm hoàn chỉnh trọn vẹn ngay từ đầu.

---

## 10. BẢNG ĐỐI CHIẾU NHANH: TỐI KỴ CẦN TRÁNH & CHUẨN MỰC ÁP DỤNG

| Khía cạnh | Lối làm gây ức chế (Tuyệt đối tránh) | Phong cách chuẩn gu (Bắt buộc áp dụng) |
|---|---|---|
| **Tư duy tính năng** | Thêm tính năng "làm màu", giả lập cầu kỳ, bảo mật/kiểm tra thừa cho công cụ chạy nội bộ | Thực dụng tối giản (`YAGNI`), chỉ giữ thành phần sinh giá trị thực chất |
| **Mức độ trừu tượng** | Bọc bài toán nhỏ trong hàng tá lớp/khung nặng nề, hoặc nhồi bài toán lớn vào 1 tệp rối | Trừu tượng hóa tương xứng (`Right-Sizing`) đúng với độ phức tạp thật |
| **Kiến trúc lõi** | Nhét tên riêng, hằng số, nhánh `if` của phân hệ con vào tệp điều phối / `utils` chung | Tầng lõi và tiện ích chung trung lập 100% (`Orthogonality` / `Anti-Centric`) |
| **Công cụ gắn thêm** | Trộn lẫn gói nội bộ dự án mẹ vào tệp chính khiến không thể tách ra chạy lẻ | Tách tệp cốt lõi chạy độc lập hoàn toàn + tệp cầu nối (`adapter`) cực mỏng |
| **Đặt tên** | Viết tắt cụt (`cfg`, `msg`, `btn`, `acc`, `cd`), tạo `alias` tắt, đặt tên lệch vai trò gốc | Tiếng Anh đầy đủ (`config`, `message`, `button`, `account`), đúng bản chất gốc |
| **Biến & hằng số** | Gán biến tạm dùng 1 lần (`x = a[0]`), ghép đường dẫn rườm rà, nhân bản ID ra nhiều tệp | Truyền trực tiếp biểu thức ngắn, gọi thẳng đường dẫn tĩnh, một nguồn chân lý (`SSOT`) |
| **Khóa định danh** | Tự sinh `UUID` ngẫu nhiên kèm bảng ánh xạ phụ trợ khi đã có định danh tự nhiên | Ghép trực tiếp các thuộc tính độc nhất sẵn có làm khóa tự nhiên (`Natural Key`) |
| **Hình thức mã** | Chú thích rườm rà, `docstring` thủ tục, giữ hàm/biến chết, tệp `__init__.py` rỗng | Mã tự giải thích không chú thích (`Zero-Comment`), xóa sạch 100% mã chết & tệp thừa |
| **Nhập thư viện & chuỗi** | `from pkg import a, b, c...` dễ trùng tên; trộn lẫn nháy đơn/kép; lồng `if/else` sâu | `import pkg` gọi `pkg.func`; thống nhất nháy đơn `'...'`; trả về sớm (`Guard Clauses`) |
| **Luồng & hiệu suất** | Hỏi dò `sleep` định kỳ (`polling`), chạy tác vụ nặng chặn đứng vòng lặp bất đồng bộ | Hướng sự kiện đẩy (`Event-Driven`), lọc trùng, đẩy tác vụ nặng sang luồng nền |
| **Kiểm soát lỗi** | Rải `try/except` nuốt lỗi nội bộ; xả `traceback` dài cho lỗi mạng/tương tác tạm thời | Nội bộ `Fail-Fast`; bọc `timeout`/`retry` ở biên ngoài; lỗi tạm chỉ ghi 1 dòng cảnh báo |
| **Nhật ký (`Log`)** | Lặp tên phân hệ trong nội dung, in `INFO` ở mọi bước đệm, in số giây lẻ/micro-giây | Định danh `phân_hệ.tác_nhân`, 1 dòng `INFO` nguyên tử/chu trình, thời gian `13h 15m 6s` |
| **Tài liệu & giao tiếp** | Văn mẫu AI sáo rỗng (*"Không chỉ X mà còn Y"*), giải thích dài dòng, chỉ đâu sửa đấy | Ngắn gọn trực diện như người thật, đọc toàn diện, suy rộng "nói 1 hiểu 10" |
