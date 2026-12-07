import { render, act, fireEvent } from "@testing-library/react";
import { PhotoLightbox } from "../PhotoLightbox";
import { api } from "../../lib/api";

jest.mock("../../lib/api");

beforeEach(() => {
  const blob = new Blob([new Uint8Array([0xff, 0xd8])], { type: "image/jpeg" });
  (api.photos.get as jest.Mock).mockResolvedValue(blob);
  jest.spyOn(URL, "createObjectURL").mockReturnValue("blob:fake");
  jest.spyOn(URL, "revokeObjectURL").mockImplementation(() => {});
});

it("navigates with ArrowRight and closes on Escape", () => {
  const onClose = jest.fn();
  const onIndex = jest.fn();
  render(
    <PhotoLightbox
      photoIds={["a", "b", "c"]}
      index={1}
      onIndexChange={onIndex}
      onClose={onClose}
    />
  );

  act(() => {
    window.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowRight" }));
  });
  expect(onIndex).toHaveBeenCalledWith(2);

  act(() => {
    window.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowLeft" }));
  });
  expect(onIndex).toHaveBeenCalledWith(0);

  act(() => {
    window.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape" }));
  });
  expect(onClose).toHaveBeenCalled();
});

it("row 61: after a photo fails, moving to the next hides the error at once", async () => {
  (api.photos.get as jest.Mock).mockReset()
    .mockRejectedValueOnce(new Error("nope"))
    .mockReturnValueOnce(new Promise(() => {}));
  const props = { photoIds: ["a", "b"], onIndexChange: jest.fn(), onClose: jest.fn() };
  const { rerender, findByRole, queryByRole } = render(<PhotoLightbox {...props} index={0} />);
  expect(await findByRole("alert")).toHaveTextContent("failed to load photo");
  rerender(<PhotoLightbox {...props} index={1} />);
  expect(queryByRole("alert")).toBeNull();
});

describe("row 90: previous and next buttons, swipe, position", () => {
  function setup(index: number, ids = ["a", "b", "c"]) {
    const onIndexChange = jest.fn();
    const onClose = jest.fn();
    const utils = render(
      <PhotoLightbox photoIds={ids} index={index} onIndexChange={onIndexChange} onClose={onClose} />
    );
    return { ...utils, onIndexChange, onClose };
  }

  it("shows labelled previous and next buttons in the middle of the list", () => {
    const { getByRole } = setup(1);
    expect(getByRole("button", { name: "Previous photo" })).toBeInTheDocument();
    expect(getByRole("button", { name: "Next photo" })).toBeInTheDocument();
  });

  it("next and previous move without closing the viewer", () => {
    const { getByRole, onIndexChange, onClose } = setup(1);
    fireEvent.click(getByRole("button", { name: "Next photo" }));
    expect(onIndexChange).toHaveBeenLastCalledWith(2);
    fireEvent.click(getByRole("button", { name: "Previous photo" }));
    expect(onIndexChange).toHaveBeenLastCalledWith(0);
    expect(onClose).not.toHaveBeenCalled();
  });

  it("no previous on the first photo, no next on the last (no wrap-around)", () => {
    const first = setup(0);
    expect(first.queryByRole("button", { name: "Previous photo" })).toBeNull();
    expect(first.getByRole("button", { name: "Next photo" })).toBeInTheDocument();
    first.unmount();
    const last = setup(2);
    expect(last.queryByRole("button", { name: "Next photo" })).toBeNull();
    expect(last.getByRole("button", { name: "Previous photo" })).toBeInTheDocument();
  });

  it("no arrows and no count with a single photo", () => {
    const { queryByRole, queryByText } = setup(0, ["only"]);
    expect(queryByRole("button", { name: "Previous photo" })).toBeNull();
    expect(queryByRole("button", { name: "Next photo" })).toBeNull();
    expect(queryByText(/of 1/)).toBeNull();
  });

  it('says where you are, like "2 of 3"', () => {
    const { getByText } = setup(1);
    expect(getByText("2 of 3")).toBeInTheDocument();
  });

  it("a swipe left goes to the next photo, a swipe right to the previous", () => {
    const { getByRole, onIndexChange, onClose } = setup(1);
    const dialog = getByRole("dialog");
    fireEvent.touchStart(dialog, { touches: [{ clientX: 300, clientY: 200 }] });
    fireEvent.touchEnd(dialog, { changedTouches: [{ clientX: 150, clientY: 210 }] });
    expect(onIndexChange).toHaveBeenLastCalledWith(2);
    fireEvent.touchStart(dialog, { touches: [{ clientX: 100, clientY: 200 }] });
    fireEvent.touchEnd(dialog, { changedTouches: [{ clientX: 260, clientY: 190 }] });
    expect(onIndexChange).toHaveBeenLastCalledWith(0);
    expect(onClose).not.toHaveBeenCalled();
  });

  it("a short or mostly vertical touch is not a swipe", () => {
    const { getByRole, onIndexChange } = setup(1);
    const dialog = getByRole("dialog");
    fireEvent.touchStart(dialog, { touches: [{ clientX: 200, clientY: 200 }] });
    fireEvent.touchEnd(dialog, { changedTouches: [{ clientX: 180, clientY: 205 }] });
    fireEvent.touchStart(dialog, { touches: [{ clientX: 200, clientY: 100 }] });
    fireEvent.touchEnd(dialog, { changedTouches: [{ clientX: 120, clientY: 400 }] });
    expect(onIndexChange).not.toHaveBeenCalled();
  });

  it("a swipe past the last photo does nothing", () => {
    const { getByRole, onIndexChange } = setup(2);
    const dialog = getByRole("dialog");
    fireEvent.touchStart(dialog, { touches: [{ clientX: 300, clientY: 200 }] });
    fireEvent.touchEnd(dialog, { changedTouches: [{ clientX: 100, clientY: 200 }] });
    expect(onIndexChange).not.toHaveBeenCalled();
  });
});
